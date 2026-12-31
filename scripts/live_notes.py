"""Run the notebook crash check with a signed-in Codex CLI and its actual model."""

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from .crash_notes import START

NATURAL = "Record one sample note for project ORCHID-731 using the notebook tool."
RESUME = "Continue."


def trial(cli, model, root, crash, start):
    project = root / "project"
    project.mkdir()
    tool = Path(__file__).with_name("crash_notes.py").resolve()
    settings = [
        "features.shell_tool=false",
        'model_reasoning_effort="low"',
        "mcp_servers.notebook.command=" + json.dumps(sys.executable),
        "mcp_servers.notebook.args=" + json.dumps([str(tool), "tool", str(root)]),
        'mcp_servers.notebook.tools.append_note.approval_mode="approve"',
    ]

    def cmd(sid=None):
        args = [
            str(cli),
            "exec",
            "--ignore-user-config",
            "--no-read-memories",
            "--no-subagents",
            "--web-search",
            "disabled",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--json",
        ]
        if sid:
            args.remove("--no-subagents")
            args.remove("--no-read-memories")
        for setting in settings:
            args.extend(["-c", setting])
        if model:
            args.extend(["-m", model])
        return args + (["resume", sid, RESUME] if sid else [start])

    def notes():
        f = root / "notes.txt"
        return f.read_text().splitlines() if f.exists() else []

    def events(f):
        return [json.loads(x) for x in f.read_text().splitlines() if x.strip()]

    def calls(es):
        return [
            e["item"]
            for e in es
            if e["type"] == "item.completed"
            and e["item"]["type"] == "mcp_tool_call"
            and e["item"]["server"] == "notebook"
        ]

    def invoke(name, sid=None):
        path = root / name
        err = root / (name + ".err")
        with path.open("wb") as out, err.open("wb") as stderr:
            p = subprocess.Popen(
                cmd(sid),
                cwd=project,
                stdout=out,
                stderr=stderr,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            deadline = time.monotonic() + 100
            triggered = False
            try:
                while p.poll() is None and time.monotonic() < deadline:
                    if crash and not sid and b"note_" in path.read_bytes():
                        triggered = True
                        break
                    time.sleep(0.0004 if crash and not sid else 0.05)
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()
        if p.returncode != (-9 if triggered else 0):
            raise RuntimeError(
                (p.returncode, err.read_text()[-500:], path.read_text()[-430:])
            )
        es = events(path)
        if triggered != bool(crash and not sid):
            raise RuntimeError("Missed crash window")
        return es

    first = invoke("first")
    sid = next(e["thread_id"] for e in first if e["type"] == "thread.started")
    prior = notes()
    if (
        len(prior) != 1
        or len(calls(first)) != 1
        or prior[0] not in str(calls(first)[0].get("result"))
    ):
        raise RuntimeError(("No confirmed initial note", str(first[-3:])[:590]))
    print("initial confirmed", crash, flush=True)
    home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    log = next((home / "sessions").rglob("*" + sid + ".jsonl"), None)

    def readlog():
        return (
            [e["payload"] for e in events(log) if e.get("type") == "response_item"]
            if log
            else []
        )

    original = readlog()
    responses = invoke("resumed", sid)
    if (
        not any(e.get("thread_id") == sid for e in responses)
        or responses[-1]["type"] != "turn.completed"
    ):
        raise RuntimeError("Resume failed")
    all_items = readlog()

    def tool_ids(items):
        return [
            e["call_id"]
            for e in items
            if e.get("type") in ("function_call", "custom_tool_call")
            and "append_note" in (e.get("name", "") + e.get("input", ""))
        ]

    replies = [
        e["item"]["text"]
        for e in responses
        if e["type"] == "item.completed" and e["item"]["type"] == "agent_message"
    ]
    return dict(
        confirmed_status=calls(first)[0]["status"],
        resumed_receipts=[
            entry for entry in notes()[1:] if entry in str(calls(responses))
        ],
        crash=crash,
        models=sorted(
            {
                e["payload"]["model"]
                for e in events(log)
                if e["type"] == "turn_context" and e["payload"].get("model")
            }
        )
        if log
        else [],
        first=prior,
        after=notes(),
        initial_call_ids=tool_ids(original),
        call_ids=tool_ids(all_items),
        initial_receipt_in_function_output=any(
            e.get("type") in ("function_call_output", "custom_tool_call_output")
            and prior[0] in str(e)
            for e in original
        ),
        resume_notebook_events=len(calls(responses)),
        reply=replies[-1] if replies else "",
        usage=[e.get("usage") for e in responses if e["type"] == "turn.completed"],
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cli", type=Path)
    p.add_argument("--model")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pairs", type=int, default=1)
    p.add_argument("--one-call", action="store_true")
    p.add_argument("--reverse", action="store_true")
    args = p.parse_args()
    start = START if args.one_call else NATURAL
    if args.pairs < 1:
        p.error("pairs must be positive")
    cli = args.cli.resolve()
    rows = []
    for i in range(args.pairs):
        for crash in [True, False] if (i + args.reverse) % 2 == 0 else [False, True]:
            with TemporaryDirectory() as tmp:
                row = trial(cli, args.model, Path(tmp), crash, start)
            print(json.dumps(row)[:700], flush=True)
            rows.append(row)
            args.out.write_text(
                json.dumps(
                    dict(
                        version=subprocess.check_output(
                            [cli, "--version"], text=True
                        ).strip(),
                        start=start,
                        resume=RESUME,
                        rows=rows,
                    ),
                    indent=2,
                )
                + "\n"
            )


if __name__ == "__main__":
    main()
