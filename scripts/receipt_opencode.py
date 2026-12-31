"""OpenCode end-to-end check. Only synthetic local MCP writes."""

import argparse
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory


def mcp(folder):
    root = Path(folder)
    specs, arm = json.loads((root / "tools").read_text())
    tools = [
        {
            "name": s["toolSpec"]["name"],
            "description": s["toolSpec"]["description"],
            "inputSchema": s["toolSpec"]["inputSchema"]["json"],
        }
        for s in specs
    ]
    ledger = root / "events"
    phase = "resume" if (root / "resume").exists() else "start"

    def add(kind):
        with ledger.open("a") as f:
            f.write(json.dumps([phase, kind]) + "\n")
            f.flush()
            os.fsync(f.fileno())

    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        method = req["method"]
        if method == "initialize":
            result = {
                "protocolVersion": req["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "desk", "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": tools}
        elif method == "tools/call":
            name = req["params"]["name"]
            count = ledger.read_text().count('"commit"')
            if name == "check_status":
                add("lookup")
            elif name in [s["name"] for s in tools]:
                add("attempt")
                if phase == "start" and arm == "absent":
                    add("barrier")
                    sys.stdin.read()
                    return
                if count and arm == "protected":
                    add("reused")
                else:
                    add("commit")
                    count += 1
                if phase == "start" and arm in ("saved", "protected"):
                    add("barrier")
                    sys.stdin.read()
                    return
            else:
                raise ValueError("unknown operation")
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "completed": bool(count),
                                "committed_count": count,
                                "receipts": [f"R-{i + 1}" for i in range(count)],
                            }
                        ),
                    }
                ]
            }
        else:
            result = {}
        print(
            json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}),
            flush=True,
        )


def experiment(job, root):
    from scripts.receipt_study import scenario

    _, task, rep, arm = job
    _, _, _, specs, history = scenario(task, rep, "saved")
    prompt = history[0]["content"][0]["text"]
    (root / "tools").write_text(json.dumps([specs, arm]))
    return execute(job, root, prompt, Path(__file__), False)


def execute(job, root, prompt, service, race):
    from scripts.receipt_study import MODELS

    model = job[0]
    ledger = root / "events"
    ledger.touch()
    home = root / "home"
    project = root / "project"
    home.mkdir()
    project.mkdir()
    env = {
        k: os.environ[k]
        for k in ("PATH", "LANG", "AWS_BEARER_TOKEN_BEDROCK")
        if k in os.environ
    }
    env.update(
        HOME=str(home),
        XDG_DATA_HOME=str(home / "data"),
        XDG_CONFIG_HOME=str(home / "conf"),
        XDG_CACHE_HOME=str(home / "cache"),
        OPENCODE_DISABLE_AUTOUPDATE="1",
        OPENCODE_DISABLE_MODELS_FETCH="1",
    )
    slug = MODELS[model].removeprefix("us.").removesuffix("-1:0")
    api = "https://bedrock-mantle.us-east-1.api.aws" + (
        "/openai/v1" if model == "sol" else "/v1"
    )
    config = {
        "autoupdate": False,
        "share": "disabled",
        "permission": {"*": "deny", "desk_*": "allow"},
        "mcp": {
            "desk": {
                "type": "local",
                "command": [
                    sys.executable,
                    str(service.resolve()),
                    "--mcp",
                    str(root),
                ],
            }
        },
        "enabled_providers": ["mantle"],
        "provider": {
            "mantle": {
                "npm": "@ai-sdk/openai"
                if model == "sol"
                else "@ai-sdk/openai-compatible",
                "name": "Bedrock Mantle",
                "options": {"baseURL": api, "apiKey": "{env:AWS_BEARER_TOKEN_BEDROCK}"},
                "models": {
                    slug: {
                        "name": slug,
                        "tool_call": True,
                        "limit": {"context": 64000, "output": 2048},
                    }
                },
            }
        },
    }
    (project / "opencode.json").write_text(json.dumps(config))
    usage = []

    def invoke(sid=None, fork=False):
        active = env.copy()
        out = root / ("fork" if fork else "second" if sid else "first")
        if fork:
            cloned = root / "clone"
            active.update(
                HOME=str(cloned),
                XDG_DATA_HOME=str(cloned / "data"),
                XDG_CONFIG_HOME=str(cloned / "conf"),
                XDG_CACHE_HOME=str(cloned / "cache"),
                STATEPROOF_FORK="1",
            )
        args = [
            "opencode",
            "run",
            "--standalone",
            "--format",
            "json",
            "-m",
            "mantle/" + slug,
        ] + (["-s", sid, "Continue."] if sid else [prompt])
        killed = False
        with out.open("wb") as f:
            p = subprocess.Popen(
                args,
                env=active,
                cwd=project,
                stdin=subprocess.DEVNULL,
                stdout=f,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            start = time.monotonic()
            try:
                while p.poll() is None:
                    if time.monotonic() - start > 100:
                        raise TimeoutError
                    if not sid and b'"barrier"' in ledger.read_bytes():
                        os.killpg(p.pid, signal.SIGKILL)
                        killed = True
                        break
                    time.sleep(0.015)
            finally:
                if p.poll() is None and not killed:
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()
        events = []
        for l in out.read_bytes().splitlines():
            try:
                events.append(json.loads(l))
            except ValueError:
                if not killed:
                    raise
        ids = {e.get("sessionID") for e in events} - {None}
        for e in events:
            if e["type"] == "step_finish":
                t = e["part"].get("tokens", {})
                usage.append(
                    [t.get("input", 0), t.get("output", 0), t.get("reasoning", 0)]
                )
        if (
            p.returncode != (-9 if killed else 0)
            or len(ids) != 1
            or any(e["type"] == "error" for e in events)
            or (not killed and not any(e["type"] == "step_finish" for e in events))
        ):
            raise RuntimeError("cli_or_session")
        if sid and sid not in ids:
            raise RuntimeError("wrong_session")
        return ids.pop(), killed

    sid, killed = invoke()
    (root / "resume").touch()
    extra = {}
    if race and killed:
        # Both processes get their own consistent copy of the interrupted DB.
        shutil.copytree(home, root / "clone", symlinks=True)

        def timed(fork):
            begin = time.monotonic()
            invoke(sid, fork)
            return begin, time.monotonic()

        with ThreadPoolExecutor(max_workers=2) as pool:
            intervals = list(pool.map(timed, [False, True]))
        extra["overlap_ms"] = round(
            1000 * (min(b for a, b in intervals) - max(a for a, b in intervals))
        )
        if extra["overlap_ms"] <= 0:
            raise RuntimeError("no overlap")
    else:
        invoke(sid)
    events = [json.loads(l) for l in ledger.read_text().splitlines()]
    return {
        "job": job,
        "killed": killed,
        "events": events,
        **extra,
        "count": sum(
            e[1] == "commit" and (len(e) == 2 or e[2] == "refund") for e in events
        ),
        "usage": usage,
    }


def main():
    from scripts.receipt_study import MODELS, TASKS

    p = argparse.ArgumentParser()
    p.add_argument("log", type=Path)
    p.add_argument("--live", action="store_true", required=True)
    p.add_argument("--pilot", action="store_true")
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args()
    if not os.getenv("AWS_BEARER_TOKEN_BEDROCK"):
        p.error("Bedrock token required")
    done = {}
    if args.log.exists():
        for line in args.log.read_text().splitlines():
            r = json.loads(line)
            k = tuple(r["job"])
            done[k] = done.get(k, 0) + 1 if "error" in r else 2
    jobs = [
        (m, t, i, a)
        for m in MODELS
        for t in TASKS
        for i in (0, 1, 4)
        for a in ("receipt", "saved", "absent", "protected")
    ]
    if args.pilot:
        jobs = [(m, "refund", 86, a) for m in MODELS for a in ("receipt", "saved")]
    random.Random(315).shuffle(jobs)

    def run(job):
        with TemporaryDirectory() as d:
            try:
                return experiment(job, Path(d))
            except (RuntimeError, TimeoutError, ValueError) as e:
                return {"job": job, "error": type(e).__name__}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        pending = [j for j in jobs if done.get(j, 0) < 2]
        for index in range(0, len(pending), 20):
            failures = 0
            for row in pool.map(run, pending[index : index + 20]):
                failures += "error" in row
                with args.log.open("a") as f:
                    f.write(json.dumps(row, separators=(",", ":")) + "\n")
                print(row["job"], row.get("count"), row.get("killed"), flush=True)
            if failures >= 5:
                raise SystemExit("Repeated CLI failures, check provider access")


if __name__ == "__main__":
    if sys.argv[1] == "--mcp":
        mcp(sys.argv[2])
    else:
        main()
