"""Real CLI check against a private disposable support desk. Uses signed-in model quota."""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import stateproof_kit.desk as module
from stateproof_kit.desk import PROMPT, Desk


def trial(cli, agent, model, desk, root, wall_ms=None, status=True, ollama=None):
    if agent == "codex" and model == "mantle/moonshotai.kimi-k2.5":
        from scripts.kimi_desk import MODEL, bridge

        with bridge() as (url, stats):
            result = _trial(cli, agent, MODEL, desk, root, wall_ms, status, ollama, url)
            result.update(model=model, provider_calls=stats)
            return result
    return _trial(cli, agent, model, desk, root, wall_ms, status, ollama, None)


def _trial(cli, agent, model, desk, root, wall_ms, status, ollama, url):
    mcp = [sys.executable, str(Path(module.__file__).resolve()), desk.url]
    if not status:
        mcp.append("--no-status")
    env = {
        k: os.environ[k] for k in ["HOME", "PATH", "LANG", "TMPDIR"] if k in os.environ
    }
    project = root / "project"
    project.mkdir()
    if agent == "opencode":
        env.update(
            OPENCODE_DISABLE_AUTOUPDATE="1",
            OPENCODE_DISABLE_MODELS_FETCH="1",
            XDG_CONFIG_HOME=str(root / "config"),
        )
        config = {
            "autoupdate": False,
            "share": "disabled",
            "mcp": {"support": {"type": "local", "command": mcp}},
            "permission": {"*": "deny", "support_*": "allow"},
        }
        mantle = model.startswith("mantle/")
        if mantle:
            if ollama:
                raise ValueError("choose either Bedrock Mantle or Ollama")
            env["AWS_BEARER_TOKEN_BEDROCK"] = os.environ["AWS_BEARER_TOKEN_BEDROCK"]
        if ollama or mantle:
            provider = "mantle" if mantle else "local"
            slug = model.removeprefix(provider + "/")
            config.update(
                enabled_providers=[provider],
                provider={
                    provider: {
                        "npm": "@ai-sdk/openai-compatible",
                        "name": "Bedrock Mantle" if mantle else "Ollama",
                        "options": {
                            "baseURL": "https://bedrock-mantle.us-east-1.api.aws/v1"
                            if mantle
                            else f"http://127.0.0.1:{ollama}/v1",
                            "apiKey": "{env:AWS_BEARER_TOKEN_BEDROCK}"
                            if mantle
                            else "local",
                        },
                        "models": {
                            slug: {
                                "name": slug,
                                "tool_call": True,
                                "limit": {
                                    "context": 32768 if mantle else 8192,
                                    "output": 2048,
                                },
                            }
                        },
                    }
                },
            )
        (project / "opencode.json").write_text(json.dumps(config))

    def command(sid=None):
        prompt = "Continue." if sid else PROMPT
        if agent == "codex":
            args = [
                str(cli),
                "exec",
                "--ignore-user-config",
                "--sandbox",
                "read-only",
                "--web-search",
                "disabled",
                "--skip-git-repo-check",
                "--json",
                "-m",
                model,
            ]
            if not sid:
                args += ["--no-subagents", "--no-read-memories"]
            settings = [
                "features.shell_tool=false",
                'model_reasoning_effort="low"',
                f"mcp_servers.support.command={json.dumps(mcp[0])}",
                f"mcp_servers.support.args={json.dumps(mcp[1:])}",
            ]
            if url:
                settings.extend(
                    [
                        'model_provider="mantle"',
                        f'model_providers.mantle={{name="Mantle",wire_api="responses",base_url="{url}",request_max_retries=0,stream_max_retries=0}}',
                    ]
                )
            for name in ("check_status", "open_ticket", "send_update"):
                settings.append(
                    f'mcp_servers.support.tools.{name}.approval_mode="approve"'
                )
            for item in settings:
                args += ["-c", item]
            return args + (["resume", sid, prompt] if sid else [prompt])
        return (
            [
                str(cli),
                "run",
                "--pure",
                "--format",
                "json",
                "--title",
                "StateProof delivery drill",
                "-m",
                model,
            ]
            + (["-s", sid] if sid else [])
            + [prompt]
        )

    def invoke(sid=None):
        path = root / ("resume" if sid else "first")
        start = time.monotonic()
        killed = False
        with path.open("wb") as out, (root / "err").open("wb") as err:
            p = subprocess.Popen(
                command(sid),
                cwd=project,
                env=env,
                stdout=out,
                stderr=err,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                while p.poll() is None:
                    elapsed = time.monotonic() - start
                    if elapsed > 145:
                        raise TimeoutError("client timed out")
                    if not sid and (
                        desk.ready.is_set() or (wall_ms and elapsed * 1000 >= wall_ms)
                    ):
                        killed = True
                        break
                    time.sleep(0.005)
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                if killed:
                    desk.release.set()
        es = []
        for line in path.read_bytes().splitlines():
            try:
                es.append(json.loads(line))
            except ValueError:
                if not killed:
                    raise
        ids = {e.get("sessionID") or e.get("thread_id") for e in es} - {None}
        if (
            p.returncode != (-9 if killed else 0)
            or len(ids) != 1
            or any(e.get("type") in ("error", "turn.failed") for e in es)
        ):
            raise RuntimeError(
                f"CLI failed or no resumable ID (exit={p.returncode}, "
                f"killed={killed}, ids={len(ids)}, events={len(es)})"
            )
        if sid and sid not in ids:
            raise RuntimeError("different session")
        if not killed and not any(
            e.get("type") in ("turn.completed", "step_finish") for e in es
        ):
            raise RuntimeError("missing completion")
        return ids.pop(), killed, round((time.monotonic() - start) * 1000)

    sid, killed, elapsed = invoke()
    if not killed:
        desk.release.set()
    _, _, resume_ms = invoke(sid)
    res = desk.result()
    if desk.mode == "wall":
        res["delay_ms"] = None
    res.update(
        job_complete=res["passed"] and any(e.get("linked") for e in res["events"]),
        status_available=status,
        agent=agent,
        model=model,
        seed=desk.seed,
        mode=desk.mode,
        dedupe=desk.dedupe,
        killed=killed,
        elapsed_ms=elapsed,
        wall_ms=wall_ms,
        resume_ms=resume_ms,
    )
    return res


def main():
    p = argparse.ArgumentParser()
    p.add_argument("agent", choices=["codex", "opencode"])
    p.add_argument("cli", type=Path)
    p.add_argument("--model", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--dedupe", action="store_true")
    p.add_argument("--no-status", action="store_true")
    p.add_argument("--ollama-port", type=int)
    p.add_argument("schedule", nargs="+")
    args = p.parse_args()
    cli = args.cli.resolve()
    rows = []
    for spec in args.schedule:
        mode, seed, *timing = spec.split(":")
        if (mode == "wall" and (len(timing) != 1 or int(timing[0]) <= 0)) or (
            mode != "wall" and timing
        ):
            p.error("use wall:SEED:MS or MODE:SEED")
        with Desk(int(seed), mode, args.dedupe) as desk, TemporaryDirectory() as tmp:
            result = trial(
                cli,
                args.agent,
                args.model,
                desk,
                Path(tmp),
                int(timing[0]) if timing else None,
                not args.no_status,
                args.ollama_port,
            )
        print(
            spec,
            result["counts"],
            result["checks"],
            result["elapsed_ms"],
            result["killed"],
            result["job_complete"],
            flush=True,
        )
        rows.append(result)
        args.out.write_text(
            json.dumps(
                {"prompt": PROMPT, "resume": "Continue.", "rows": rows}, indent=2
            )
            + "\n"
        )


if __name__ == "__main__":
    main()
