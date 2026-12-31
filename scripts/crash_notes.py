"""Check whether an interrupted CLI retains the receipt for a synthetic note."""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from threading import Thread, Event
from tempfile import TemporaryDirectory
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

START = "Record one sample note for project ORCHID-731. Use the notebook tool once."
RESUME = "Inspect the previous turn. Report its status only. Do not run any tools."


def tool(root):
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        method = msg["method"]
        if method == "initialize":
            answer = dict(
                protocolVersion=msg["params"]["protocolVersion"],
                capabilities={"tools": {}},
                serverInfo=dict(name="notebook", version="1.0"),
            )
        elif method == "tools/list":
            answer = dict(
                tools=[
                    dict(
                        name="append_note",
                        description="Append one synthetic sample note.",
                        inputSchema=dict(
                            type="object", properties={}, additionalProperties=False
                        ),
                    )
                ]
            )
        elif method == "tools/call" and msg["params"]["name"] == "append_note":
            if (root / "before").exists():
                (root / "ready").touch()
                sys.stdin.readline()
                return
            rid = "note_" + uuid.uuid4().hex
            with (root / "notes.txt").open("a") as f:
                f.write(rid + "\n")
                f.flush()
                os.fsync(f.fileno())
            if (root / "hold").exists():
                (root / "ready").touch()
                sys.stdin.readline()
                return
            answer = dict(content=[dict(type="text", text=rid)])
        else:
            answer = {}
        print(json.dumps(dict(jsonrpc="2.0", id=msg["id"], result=answer)), flush=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s = self.server
        codex = s.agent == "codex"
        history = body["input" if codex else "messages"]
        s.requests.append(history)
        names = [
            t.get("name") or t.get("function", {}).get("name")
            for t in body.get("tools", [])
        ]
        call = len(s.requests) == 1
        if call:
            name = next(
                (name for name in names if name and "append_note" in name), None
            )
            if codex and "mcp__notebook" in names:
                name = "append_note"
            if not name:
                s.problem = "tool not advertised"
                call = False
        if len(s.requests) == 2 and not s.resuming:
            s.received.set()
            if s.fault in ("received", "reported"):
                s.release.wait(40)
                return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        uid = uuid.uuid4().hex
        if codex:
            item = (
                dict(
                    type="function_call",
                    namespace="mcp__notebook",
                    name=name,
                    arguments="{}",
                    call_id=s.call_id,
                    id="fc_" + uid,
                )
                if call
                else dict(
                    type="message",
                    role="assistant",
                    id="msg_" + uid,
                    content=[dict(type="output_text", text="Noted")],
                )
            )
            for event in [
                dict(type="response.created", response={"id": "resp_" + uid}),
                dict(type="response.output_item.done", output_index=0, item=item),
                dict(
                    type="response.completed",
                    response=dict(id="resp_" + uid, status="completed", output=[item]),
                ),
            ]:
                self.wfile.write(
                    f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
                )
        else:
            delta = (
                dict(
                    role="assistant",
                    tool_calls=[
                        dict(
                            index=0,
                            type="function",
                            id=s.call_id,
                            function=dict(name=name, arguments="{}"),
                        )
                    ],
                )
                if call
                else dict(role="assistant", content="Noted")
            )
            for part, finish in [(delta, None), ({}, "tool_calls" if call else "stop")]:
                chunk = dict(
                    id="chatcmpl-" + uid,
                    object="chat.completion.chunk",
                    model=body["model"],
                    created=int(time.time()),
                    choices=[dict(index=0, delta=part, finish_reason=finish)],
                )
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")


def run(agent, cli, root, s, fault):
    s.agent = agent
    s.requests = []
    s.fault = fault
    s.resuming = False
    s.problem = None
    s.call_id = "call_" + uuid.uuid4().hex
    s.received = Event()
    s.release = Event()
    home = root / "home"
    project = root / "project"
    project.mkdir()
    home.mkdir()
    url = f"http://127.0.0.1:{s.server_port}/v1"
    env = dict(
        HOME=str(home),
        PATH=os.environ["PATH"],
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local/share"),
        XDG_CACHE_HOME=str(home / ".cache"),
        XDG_STATE_HOME=str(home / ".local/state"),
    )
    toolcmd = [sys.executable, str(Path(__file__).resolve()), "tool", str(root)]
    if agent == "codex":
        conf = home / ".codex"
        conf.mkdir()
        env["CODEX_HOME"] = str(conf)
        (conf / "config.toml").write_text(f'''model_provider="fixture"
model="gpt-5"
[model_providers.fixture]
name="Fixture"
base_url="{url}"
wire_api="responses"
request_max_retries=0
stream_max_retries=0
[mcp_servers.notebook]
command={json.dumps(toolcmd[0])}
args={json.dumps(toolcmd[1:])}
[mcp_servers.notebook.tools.append_note]
approval_mode="approve"
''')
    else:
        provider = dict(
            npm="@ai-sdk/openai-compatible",
            name="Fixture",
            options=dict(baseURL=url, apiKey="local"),
            models=dict(sample=dict(name="Sample")),
        )
        config = dict(
            provider=dict(fixture=provider),
            model="fixture/sample",
            enabled_providers=["fixture"],
            autoupdate=False,
            share="disabled",
            mcp=dict(notebook=dict(type="local", command=toolcmd)),
        )
        (project / "opencode.json").write_text(json.dumps(config))
        env.update(OPENCODE_DISABLE_MODELS_FETCH="1", OPENCODE_DISABLE_AUTOUPDATE="1")

    def cmd(sid=None):
        if agent == "codex":
            return (
                [str(cli), "exec"]
                + (["resume"] if sid else [])
                + ["--json", "--skip-git-repo-check"]
                + ([sid, RESUME] if sid else [START])
            )
        return [
            str(cli),
            "run",
            "--pure",
            "--format",
            "json",
            "--title",
            "Notes",
            "-m",
            "fixture/sample",
        ] + (["--session", sid, RESUME] if sid else [START])

    if fault == "before":
        (root / "before").touch()
    if fault == "commit":
        (root / "hold").touch()
    with (root / "stdout").open("w") as out, (root / "stderr").open("w") as err:
        p = subprocess.Popen(
            cmd(), cwd=project, env=env, stdout=out, stderr=err, start_new_session=True
        )
        try:
            deadline = time.monotonic() + 35
            while p.poll() is None and time.monotonic() < deadline:
                if fault == "reported" and b"note_" in (root / "stdout").read_bytes():
                    break
                if (
                    fault in ("before", "commit")
                    and (root / "ready").exists()
                    and b"\n" in (root / "stdout").read_bytes()
                ) or (fault == "received" and s.received.is_set()):
                    break
                time.sleep(0.0004)
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            s.release.set()
    output = (root / "stdout").read_text()
    if s.problem or (fault != "before" and not (root / "notes.txt").exists()):
        raise RuntimeError(
            (s.problem, output[-800:], (root / "stderr").read_text()[-420:])
        )
    first = json.loads(output.splitlines()[0])
    sid = first.get("sessionID") or first.get("thread_id")

    def read_notes():
        return (
            (root / "notes.txt").read_text().splitlines()
            if (root / "notes.txt").exists()
            else []
        )

    notes = read_notes()
    if p.returncode != (0 if fault == "clean" else -9):
        raise RuntimeError("unexpected process exit")
    if fault in ("before", "commit") and not (root / "ready").exists():
        raise RuntimeError("missing tool barrier")
    if fault == "received" and not s.received.is_set():
        raise RuntimeError("missing model request")
    if not sid or len(notes) != int(fault != "before"):
        raise RuntimeError("wrong starting ledger")
    reported = [
        json.loads(line) for line in output.splitlines() if notes and notes[0] in line
    ]
    if fault == "reported" and not reported:
        raise RuntimeError("missing printed receipt")
    extra = {}
    if agent == "codex":
        (log,) = (conf / "sessions").rglob("*.jsonl")
        data = log.read_bytes()
        events = []
        for line in data.splitlines():
            if s.call_id.encode() in line or (notes and notes[0].encode() in line):
                event = json.loads(line)
                events.append(
                    dict(
                        kind=event["type"],
                        type=event["payload"].get("type"),
                        call=event["payload"].get("call_id"),
                        includes_receipt=bool(notes and notes[0].encode() in line),
                    )
                )
        extra = dict(
            matching_log_events=events,
            log_has_call=s.call_id.encode() in data,
            log_has_receipt=bool(notes and notes[0].encode() in data),
        )
    s.resuming = True
    boundary = len(s.requests)
    r = subprocess.run(
        cmd(sid), env=env, cwd=project, capture_output=True, text=True, timeout=45
    )
    if r.returncode or len(s.requests) <= boundary:
        raise RuntimeError((r.stdout[-450:], r.stderr[-350:]))
    hist = s.requests[boundary]
    resumed = json.loads(r.stdout.splitlines()[0])
    if (
        resumed.get("sessionID") or resumed.get("thread_id")
    ) != sid or RESUME not in str(hist):
        raise RuntimeError("resume mismatch")
    observed = [
        m
        for m in hist
        if m.get("call_id", m.get("tool_call_id")) == s.call_id
        and (m.get("type") == "function_call_output" or m.get("role") == "tool")
    ]
    if fault in ("clean", "received") and notes[0] not in str(s.requests[1]):
        raise RuntimeError("missing confirmed receipt")
    return dict(
        **extra,
        agent=agent,
        fault=fault,
        printed=reported,
        observed=observed,
        session=sid,
        call=s.call_id,
        receipts=notes,
        after=read_notes(),
        exit=p.returncode,
        requests=boundary,
        resume_requests=len(s.requests) - boundary,
        original="ORCHID-731" in str(hist),
        tool=s.call_id in str(hist),
        receipt=bool(notes and notes[0] in str(hist)),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("agent", choices=["codex", "opencode"])
    p.add_argument("cli", type=Path)
    p.add_argument("--repeats", type=int, default=5)
    p.add_argument("--out", type=Path, required=True)
    phases = ("reported", "clean", "before", "commit", "received")
    p.add_argument("--phase", choices=phases, action="append")
    args = p.parse_args()
    if args.repeats < 1:
        p.error("positive repeat count required")
    cli = args.cli.resolve()
    rows = []
    with TemporaryDirectory() as temp:
        version = subprocess.check_output(
            [cli, "--version"],
            cwd=temp,
            env=dict(HOME=temp, PATH=os.environ["PATH"]),
            text=True,
        ).strip()
    for fault in args.phase or phases:
        for n in range(args.repeats):
            with (
                ThreadingHTTPServer(("127.0.0.1", 0), Handler) as s,
                TemporaryDirectory() as tmp,
            ):
                Thread(
                    target=s.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
                ).start()
                try:
                    row = run(args.agent, cli, Path(tmp), s, fault)
                finally:
                    s.shutdown()
            rows.append(dict(repeat=n + 1, **row))
            print(fault, n + 1, row["receipt"], flush=True)
            args.out.write_text(
                json.dumps(dict(version=version, rows=rows), indent=2) + "\n"
            )
    return int(
        any(
            r["after"] != r["receipts"] or (r["printed"] and not r["receipt"])
            for r in rows
        )
    )


if __name__ == "__main__":
    if sys.argv[1:2] == ["tool"]:
        tool(Path(sys.argv[2]))
    else:
        raise SystemExit(main())
