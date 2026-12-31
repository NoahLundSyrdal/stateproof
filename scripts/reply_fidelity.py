"""Check exact assistant text across a normal CLI exit and explicit resume."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import uuid
from tempfile import TemporaryDirectory
from threading import Thread

from stateproof_kit import Checkpoint

CASES = {
    "plain": ("Return a Python assignment for the colour blue.", 'colour = "blue"'),
    "literal": (
        "Write one Python assignment storing a changelog insertion marker.",
        'marker = "<!-- next-release -->"',
    ),
    "body": (
        "Return only the indented body of def total(price), without fences.",
        "    amount = price + 1\n    return amount",
    ),
    "emoji": (
        "Write one Python assignment for the woman technologist emoji.",
        'icon = "👩‍💻"',
    ),
}


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        if "generateContent" in self.path:
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "candidates": [
                            {
                                "content": {
                                    "role": "model",
                                    "parts": [
                                        {
                                            "text": '{"complexity":"simple","reasoning":"fixture"}'
                                        }
                                    ],
                                },
                                "finishReason": "STOP",
                            }
                        ]
                    }
                ).encode()
            )
            return
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        gemini = ":streamGenerateContent" in self.path
        history = [
            part["text"]
            for msg in req["contents" if gemini else "input"]
            if msg.get("role") == ("model" if gemini else "assistant")
            for part in msg["parts" if gemini else "content"]
            if "text" in part
        ]
        self.server.calls.append(history)
        reply = self.server.reply
        response_id = (
            "resp_" + uuid.uuid4().hex
            if not getattr(self.server, "reuse_ids", False)
            else "resp_1"
        )
        if gemini:
            data = {
                "candidates": [
                    {
                        "index": 0,
                        "content": {"role": "model", "parts": [{"text": reply}]},
                        "finishReason": "STOP",
                    }
                ]
            }
            self.wfile.write(f"data: {json.dumps(data)}\n\n".encode())
        else:
            item = {
                "type": "message",
                "id": "msg_" + uuid.uuid4().hex
                if not getattr(self.server, "reuse_ids", False)
                else "msg_1",
                "role": "assistant",
                "content": [{"type": "output_text", "text": reply}],
            }
            for event in [
                {"type": "response.created", "response": {"id": response_id}},
                {"type": "response.output_item.done", "item": item, "output_index": 0},
                {
                    "type": "response.completed",
                    "response": {
                        "id": response_id,
                        "status": "completed",
                        "output": [item],
                    },
                },
            ]:
                self.wfile.write(
                    f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
                )


def trial(cli, gemini, root, server, case, restore, cases=CASES):
    prompt, expected = cases[case]
    home = root / "home"
    project = root / "project"
    project.mkdir()
    config = home / (".gemini" if gemini else ".codex")
    config.mkdir(parents=True)
    env = dict(HOME=str(home), PATH=os.environ["PATH"])
    url = f"http://127.0.0.1:{server.server_port}"
    if gemini:
        settings = {
            "security": {"auth": {"selectedType": "gemini-api-key"}},
            "general": {"enableAutoUpdate": False},
            "privacy": {"usageStatisticsEnabled": False},
        }
        (config / "settings.json").write_text(json.dumps(settings))
        env.update(
            GEMINI_API_KEY="local",
            GOOGLE_GEMINI_BASE_URL=url,
            CI="true",
            GEMINI_CLI_NO_RELAUNCH="true",
            GEMINI_CLI_TRUST_WORKSPACE="true",
        )
    else:
        env["CODEX_HOME"] = str(config)
        (config / "config.toml").write_text(f'''model_provider="fixture"
model="gpt-5"
[model_providers.fixture]
name="Fixture"
base_url="{url}/v1"
wire_api="responses"
request_max_retries=0
stream_max_retries=0
''')

    def invoke(text, session=None):
        if gemini:
            cmd = [
                "node",
                str(cli),
                "-m",
                "gemini-2.5-flash",
                "-p",
                text,
                "--output-format",
                "json",
            ]
            if session:
                cmd += ["--resume", session]
        else:
            cmd = (
                [str(cli), "exec"]
                + (["resume"] if session else [])
                + ["--json", "--skip-git-repo-check"]
                + ([session] if session else [])
                + [text]
            )
        server.calls = []
        server.reply = "done" if session else expected
        r = subprocess.run(
            cmd, cwd=project, env=env, timeout=100, text=True, capture_output=True
        )
        if r.returncode or len(server.calls) != 1:
            raise RuntimeError((r.returncode, r.stderr[-400:], len(server.calls)))
        if gemini:
            data = json.loads(r.stdout)
            return data["session_id"], data["response"], server.calls[0]
        events = [json.loads(line) for line in r.stdout.splitlines()]
        if events[-1]["type"] != "turn.completed":
            raise RuntimeError("incomplete turn")
        sid = next(e["thread_id"] for e in events if e["type"] == "thread.started")
        answer = next(
            e["item"]["text"]
            for e in events
            if e["type"] == "item.completed" and e["item"]["type"] == "agent_message"
        )
        return sid, answer, server.calls[0]

    sid, output, initial = invoke(prompt)
    if initial or output != expected:
        raise RuntimeError(("unexpected initial output", output, initial))
    folder = next((config / "tmp").glob("*/chats")) if gemini else config / "sessions"
    (log,) = folder.rglob("*.jsonl")
    events = [json.loads(line) for line in log.read_text().splitlines()]
    if gemini:
        (recorded,) = [e["content"] for e in events if e.get("type") == "gemini"]
    else:
        (recorded,) = [
            p["text"]
            for e in events
            if e.get("type") == "response_item"
            and e["payload"].get("role") == "assistant"
            for p in e["payload"]["content"]
        ]
    ref = None
    if restore:
        store = Checkpoint(root / "store")
        ref = store.save(folder)
        folder.rename(root / "original")
        store.restore(folder, ref)
    resumed, reply, history = invoke("Review your previous answer.", sid)
    if resumed != sid or reply != "done":
        raise RuntimeError("resume failed")
    return dict(
        session=sid,
        case=case,
        checkpoint=ref,
        output=output,
        stored=recorded,
        replayed=history,
        passed=history == [output],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("agent", choices=["gemini", "codex"])
    parser.add_argument("cli", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("positive repeats required")
    gemini = args.agent == "gemini"
    cli = args.cli.resolve()
    version = (
        json.loads((cli.parents[1] / "package.json").read_text())["version"]
        if gemini
        else subprocess.check_output([cli, "--version"], text=True).strip()
    )
    rows = []
    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            for i in range(args.repeats):
                for case in CASES:
                    with TemporaryDirectory() as tmp:
                        row = trial(cli, gemini, Path(tmp), server, case, i % 2 == 1)
                    rows.append(dict(repeat=i + 1, **row))
                    print(
                        i + 1,
                        case,
                        row["stored"],
                        row["replayed"],
                        row["passed"],
                        flush=True,
                    )
                    args.out.write_text(
                        json.dumps(
                            dict(agent=args.agent, version=version, rows=rows), indent=2
                        )
                        + "\n"
                    )
        finally:
            server.shutdown()
    return int(any(not r["passed"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
