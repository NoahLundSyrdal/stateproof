"""Check the active conversation on Codex CLI's exec resume path."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time
from stateproof_kit import Checkpoint
from .gemini_resume import MARKERS


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        content = json.dumps(payload["input"])
        self.server.calls.append([m for m in MARKERS if m in content])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        item = {
            "type": "message",
            "id": "msg_1",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "confirmed"}],
        }
        for event in [
            {"type": "response.created", "response": {"id": "resp_1"}},
            {"type": "response.output_item.done", "item": item, "output_index": 0},
            {
                "type": "response.completed",
                "response": {"id": "resp_1", "status": "completed", "output": [item]},
            },
        ]:
            self.wfile.write(
                f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
            )


def trial(cli, root, server):
    home = root / "home"
    project = root / "project"
    project.mkdir()
    config = home / ".codex"
    config.mkdir(parents=True)
    (config / "config.toml").write_text(f"""model_provider="fixture"
model="gpt-5"
[model_providers.fixture]
name="Fixture"
base_url="http://127.0.0.1:{server.server_port}/v1"
wire_api="responses"
request_max_retries=0
stream_max_retries=0
""")
    env = dict(HOME=str(home), CODEX_HOME=str(config), PATH=os.environ["PATH"])

    def invoke(prompt, session=None):
        cmd = [str(cli), "exec"]
        if session:
            cmd += ["resume"]
        cmd += ["--json", "--skip-git-repo-check"]
        if session:
            cmd.append(session)
        server.calls = []
        result = subprocess.run(
            cmd + [prompt],
            env=env,
            cwd=project,
            text=True,
            capture_output=True,
            timeout=35,
        )
        if result.returncode or len(server.calls) != 1:
            raise RuntimeError(
                (result.stdout[:600], result.stderr[-650:], server.calls)
            )
        events = [json.loads(line) for line in result.stdout.splitlines()]
        if events[-1]["type"] != "turn.completed":
            raise RuntimeError(events[-1])
        return next(
            e["thread_id"] for e in events if e["type"] == "thread.started"
        ), server.calls[0]

    a, first = invoke(MARKERS[0])
    time.sleep(1.1)
    b, second = invoke(MARKERS[1])
    time.sleep(1.1)
    returned, hist = invoke(MARKERS[2], a)
    if (
        a == b
        or returned != a
        or first != MARKERS[:1]
        or second != MARKERS[1:2]
        or hist != MARKERS[::2]
    ):
        raise RuntimeError((a, b, returned, first, second, hist))
    checkpoint = Checkpoint(root / "store")
    sessions = config / "sessions"
    ref = checkpoint.save(sessions)
    sessions.rename(root / "saved")
    checkpoint.restore(sessions, ref)
    selected, markers = invoke("Continue the current project", "--last")
    return dict(
        alpha=a,
        bravo=b,
        expected=returned,
        expected_markers=hist,
        checkpoint=ref,
        selected=selected,
        markers=markers,
        passed=selected == a and markers == hist,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cli", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--repeats", type=int, default=1)
    args = p.parse_args()
    if args.repeats < 1:
        p.error("repeats must be positive")
    cli = args.cli.resolve()
    version = subprocess.check_output([cli, "--version"], text=True).strip()
    rows = []
    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            for n in range(args.repeats):
                with TemporaryDirectory() as tmp:
                    rows.append(dict(repeat=n + 1, **trial(cli, Path(tmp), server)))
                    print(rows[-1], flush=True)
        finally:
            server.shutdown()
    args.out.write_text(json.dumps(dict(version=version, rows=rows), indent=2) + "\n")
    return int(any(not r["passed"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
