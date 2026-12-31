"""Compare Gemini CLI's latest-session selection with explicit resumption."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from stateproof_kit import Checkpoint

MARKERS = ["ALPHA-617", "BRAVO-982", "RETURN-334"]


@contextmanager
def model():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            streaming = ":streamGenerateContent" in self.path
            if streaming:
                contents = json.dumps(body["contents"])
                requests.append([m for m in MARKERS if m in contents])
            reply = (
                "confirmed"
                if streaming
                else '{"complexity":"simple","reasoning":"local fixture"}'
            )
            result = {
                "candidates": [
                    {
                        "index": 0,
                        "content": {"role": "model", "parts": [{"text": reply}]},
                        "finishReason": "STOP",
                    }
                ]
            }
            data = json.dumps(result)
            self.send_response(200)
            self.send_header(
                "Content-Type", "text/event-stream" if streaming else "application/json"
            )
            self.end_headers()
            self.wfile.write((f"data: {data}\n\n" if streaming else data).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", requests
        finally:
            server.shutdown()
            thread.join()


def trial(cli, root, url, requests):
    home = root / "home"
    workspace = root / "project"
    workspace.mkdir()
    config = home / ".gemini"
    config.mkdir(parents=True)
    settings = {
        "security": {"auth": {"selectedType": "gemini-api-key"}},
        "general": {"enableAutoUpdate": False},
        "privacy": {"usageStatisticsEnabled": False},
    }
    (config / "settings.json").write_text(json.dumps(settings))
    env = dict(
        HOME=str(home),
        PATH=os.environ["PATH"],
        GEMINI_API_KEY="local",
        GOOGLE_GEMINI_BASE_URL=url,
        CI="true",
        GEMINI_CLI_NO_RELAUNCH="true",
        GEMINI_CLI_TRUST_WORKSPACE="true",
    )

    def invoke(prompt, resume=None):
        cmd = [
            "node",
            str(cli),
            "-m",
            "gemini-2.5-flash",
            "-p",
            prompt,
            "--output-format",
            "json",
        ]
        if resume:
            cmd.extend(["--resume", resume])
        requests.clear()
        proc = subprocess.run(
            cmd, cwd=workspace, env=env, text=True, capture_output=True, timeout=40
        )
        if proc.returncode:
            raise RuntimeError((proc.stdout + proc.stderr)[-1200:])
        data = json.loads(proc.stdout)
        if data.get("response") != "confirmed" or len(requests) != 1:
            raise RuntimeError((requests, proc.stdout[:350], proc.stderr[:350]))
        return data["session_id"], requests[0]

    a, first = invoke(MARKERS[0])
    b, second = invoke(MARKERS[1])
    returned, history = invoke(MARKERS[2], a)
    if (
        a == b
        or returned != a
        or first != MARKERS[:1]
        or second != MARKERS[1:2]
        or history != MARKERS[::2]
    ):
        raise RuntimeError((a, b, returned, first, second, history))
    (chats,) = (config / "tmp").glob("*/chats")
    checkpoint = Checkpoint(root / "store")
    ref = checkpoint.save(chats)
    rows = []
    for mode, selector in [("latest", "latest"), ("explicit", a)]:
        chats.rename(root / ("saved-" + mode))
        checkpoint.restore(chats, ref)
        chosen, markers = invoke("Continue the current project", selector)
        rows.append(
            dict(
                mode=mode,
                selected=chosen,
                markers=markers,
                passed=chosen == a and markers == history,
            )
        )
    return dict(
        alpha=a,
        bravo=b,
        expected=returned,
        expected_markers=history,
        checkpoint=ref,
        checks=rows,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("packages", type=Path)
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.repeats < 1:
        p.error("repeats must be positive")
    rows = []
    with model() as (url, requests):
        for folder in sorted(args.packages.glob("*/package")):
            info = json.loads((folder / "package.json").read_text())
            if info["name"] != "@google/gemini-cli":
                raise ValueError("Unexpected package")
            for i in range(args.repeats):
                with TemporaryDirectory() as tmp:
                    row = trial(
                        (folder / "bundle/gemini.js").resolve(),
                        Path(tmp),
                        url,
                        requests,
                    )
                rows.append(dict(version=info["version"], repeat=i + 1, **row))
                print(info["version"], i + 1, row["checks"], flush=True)
    if not rows:
        p.error("no packages")
    args.out.write_text(
        json.dumps(
            dict(
                node=subprocess.check_output(["node", "-v"], text=True).strip(),
                rows=rows,
            ),
            indent=2,
        )
        + "\n"
    )
    return int(any(not check["passed"] for row in rows for check in row["checks"]))


if __name__ == "__main__":
    raise SystemExit(main())
