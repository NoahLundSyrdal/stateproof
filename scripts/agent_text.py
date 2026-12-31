"""Observe text at a local Chat Completions endpoint and on explicit resume."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from tempfile import TemporaryDirectory
import os
import sqlite3
import subprocess
import json
import time
import uuid
import argparse
from .reply_fidelity import CASES
from .reply_fidelity import Endpoint, trial as codex_trial

EXTRA = {
    "newline": ("Return a single POSIX text line ending with a newline.", "alpha\n"),
    "markdown": (
        "Return a two-line Markdown hard break with a final newline.",
        "One  \nTwo\n",
    ),
    "prefix": (
        "Return a Python string prefix ending in one space, without quotes.",
        "Hello, ",
    ),
    "crlf": ("Return the two lines using CRLF, no final newline.", "alpha\r\nbeta"),
}
TESTS = {**CASES, **EXTRA}
PREFIXES = {
    "python": (
        "Return a function header including the newline and four spaces for the next line.",
        "def total(price):\n    ",
    ),
    "make": (
        "Return a Makefile target header including the newline and recipe tab.",
        "build:\n\t",
    ),
    "python-control": (
        "Return a one-line Python function.",
        "def total(price): return price",
    ),
}
ALL_TESTS = {**TESTS, **PREFIXES}


class Chat(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))

        def content(m):
            c = m.get("content", "")
            return (
                c
                if isinstance(c, str)
                else "".join(p.get("text", "") for p in (c or []))
            )

        messages = data["messages"]
        self.server.calls.append(
            [content(m) for m in messages if m["role"] == "assistant"]
        )
        reply = self.server.reply
        stream = data.get("stream", False)
        result = dict(
            id="chatcmpl-" + uuid.uuid4().hex,
            object="chat.completion.chunk" if stream else "chat.completion",
            created=int(time.time()),
            model=data["model"],
        )

        def part(text, finish):
            choice = {
                "index": 0,
                "finish_reason": finish,
                "delta" if stream else "message": {
                    "role": "assistant",
                    "content": text,
                },
            }
            return json.dumps(dict(result, choices=[choice]))

        body = (
            "data: "
            + part(reply, None)
            + "\n\ndata: "
            + part("", "stop")
            + "\n\ndata: [DONE]\n\n"
            if stream
            else part(reply, "stop")
        ).encode()
        self.send_response(200)
        self.send_header(
            "Content-Type", "text/event-stream" if stream else "application/json"
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def trial(agent, cmd, root, server, case):
    home = root / "home"
    project = root / "project"
    home.mkdir()
    project.mkdir()
    env = dict(
        HOME=str(home),
        PATH=os.environ["PATH"],
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local/share"),
        XDG_CACHE_HOME=str(home / ".cache"),
        XDG_STATE_HOME=str(home / ".local/state"),
    )
    url = f"http://127.0.0.1:{server.server_port}/v1"
    target = "fixture/sample"
    if agent == "opencode":
        provider = dict(
            npm="@ai-sdk/openai-compatible",
            name="Fixture",
            options=dict(baseURL=url, apiKey="local"),
            models=dict(sample=dict(name="Sample")),
        )
        config = dict(
            provider=dict(fixture=provider),
            model=target,
            enabled_providers=["fixture"],
            autoupdate=False,
            share="disabled",
        )
        (project / "opencode.json").write_text(json.dumps(config))
        env.update(OPENCODE_DISABLE_MODELS_FETCH="1", OPENCODE_DISABLE_AUTOUPDATE="1")
    else:
        provider = dict(
            baseUrl=url,
            apiKey="local",
            api="openai-completions",
            models=[
                dict(id="sample", name="Sample", contextWindow=128000, maxTokens=4096)
            ],
        )
        config = dict(
            models=dict(providers=dict(fixture=provider)),
            agents=dict(
                defaults=dict(
                    workspace=str(project),
                    model=dict(primary=target),
                    skipBootstrap=True,
                )
            ),
        )
        env.update(
            OPENCLAW_STATE_DIR=str(home / ".openclaw"),
            OPENCLAW_CONFIG_PATH=str(home / "openclaw.json"),
        )
        (home / "openclaw.json").write_text(json.dumps(config))
    prompt, expected = ALL_TESTS[case]
    sid = str(uuid.uuid4())

    def invoke(resume):
        server.calls = []
        server.reply = "done" if resume else expected
        text = "Review your previous answer." if resume else prompt
        if agent == "opencode":
            args = (
                [
                    "run",
                    "--pure",
                    "--format",
                    "json",
                    "--title",
                    "Text check",
                    "-m",
                    target,
                ]
                + (["--session", sid] if resume else [])
                + [text]
            )
        else:
            args = [
                "agent",
                "--local",
                "--json",
                "--session-id",
                sid,
                "--message",
                text,
            ]
        r = subprocess.run(
            cmd + args, env=env, cwd=project, capture_output=True, text=True, timeout=90
        )

        if r.returncode or not server.calls:
            raise RuntimeError((r.returncode, r.stderr[-350:], r.stdout[:180]))
        if agent == "opencode":
            events = [json.loads(line) for line in r.stdout.splitlines()]
            return (
                events[0]["sessionID"],
                "".join(x["part"]["text"] for x in events if x["type"] == "text"),
                server.calls,
            )
        data = json.loads(r.stdout)
        return (
            data["meta"]["agentMeta"]["sessionId"],
            "".join(x.get("text", "") for x in data["payloads"]),
            server.calls,
        )

    sid, output, first = invoke(False)
    if first != [[]]:
        raise RuntimeError("Unexpected initial history")
    extra = {}
    if agent == "openclaw":
        # Read the disposable fixture only. Fail loudly on schema/encoding changes.
        db = home / ".openclaw/agents/main/agent/openclaw-agent.sqlite"
        conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
        try:
            (event,) = conn.execute(
                "SELECT event_json FROM transcript_events WHERE session_id=? AND message_role='assistant' ORDER BY seq",
                (sid,),
            ).fetchall()
            message = json.loads(event[0])["message"]
            extra["stored"] = "".join(
                part["text"] for part in message["content"] if part["type"] == "text"
            )
        finally:
            conn.close()
    session, second, calls = invoke(True)
    if session != sid or second != "done" or len(calls) != 1:
        raise RuntimeError(("unexpected follow-up", second, calls))
    return dict(
        case=case,
        session=sid,
        source=expected,
        output=output,
        replayed=calls[0],
        **extra,
        output_exact=expected == output,
        resume_exact=calls[0] == [output],
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("agent", choices=["opencode", "openclaw", "codex"])
    p.add_argument("cmd", nargs="+")
    p.add_argument("--case", choices=list(ALL_TESTS), action="append")
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.repeats < 1:
        p.error("repeats must be positive")
    cmd = [str(Path(c).resolve()) for c in args.cmd]
    codex = args.agent == "codex"
    rows = []
    with TemporaryDirectory() as base:
        version = subprocess.check_output(
            cmd + ["--version"],
            env={"HOME": base, "PATH": os.environ["PATH"]},
            text=True,
            cwd=base,
        ).strip()
    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint if codex else Chat) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            for i in range(args.repeats):
                for case in args.case or TESTS:
                    with TemporaryDirectory() as tmp:
                        if codex:
                            row = codex_trial(
                                Path(cmd[0]),
                                False,
                                Path(tmp),
                                server,
                                case,
                                False,
                                ALL_TESTS,
                            )
                            row.update(
                                source=ALL_TESTS[case][1],
                                output_exact=True,
                                resume_exact=row.pop("passed"),
                            )
                        else:
                            row = trial(args.agent, cmd, Path(tmp), server, case)
                    rows.append(dict(repeat=i + 1, **row))
                    print(case, repr(row["output"]), row["replayed"], flush=True)
                    args.out.write_text(
                        json.dumps(
                            dict(agent=args.agent, version=version, rows=rows), indent=2
                        )
                        + "\n"
                    )
        finally:
            server.shutdown()
    return int(any(not r["output_exact"] or not r["resume_exact"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
