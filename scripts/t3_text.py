"""Check the T3 Code thread view and Codex history across a T3 restart."""

import argparse
import json
import os
import signal
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from http.server import ThreadingHTTPServer
from .reply_fidelity import Endpoint
from .agent_text import TESTS


def main():
    p = argparse.ArgumentParser()
    p.add_argument("t3", type=Path)
    p.add_argument("codex", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model", default="gpt-6.2-sol")
    p.add_argument(
        "--reuse-ids",
        action="store_true",
        help="Compatibility control with a stub that reuses response and item IDs",
    )
    args = p.parse_args()
    cli = str(args.t3.resolve())
    with (
        TemporaryDirectory() as tmp,
        ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server,
    ):
        server.reuse_ids = args.reuse_ids
        home = Path(tmp)
        project = home / "project"
        project.mkdir()
        base = home / "data"
        env = dict(
            HOME=str(home),
            PATH=str(args.codex.resolve().parent) + os.pathsep + os.environ["PATH"],
            CODEX_HOME=str(home / ".codex"),
        )
        (home / ".codex").mkdir()
        (home / ".codex/config.toml").write_text(f"""model_provider="fixture"
model={json.dumps(args.model)}
[model_providers.fixture]
name="Fixture"
base_url="http://127.0.0.1:{server.server_port}/v1"
wire_api="responses"
request_max_retries=0
stream_max_retries=0
""")

        def call(*cmd):
            out = subprocess.run(
                [cli, "thread", *cmd, "--base-dir", str(base), "--json"],
                env=env,
                cwd=project,
                capture_output=True,
                text=True,
                timeout=75,
            )
            if out.returncode:
                raise RuntimeError(out.stderr[:450] + out.stdout[:300])
            return json.loads(out.stdout)

        @contextmanager
        def running():
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            proc = subprocess.Popen(
                [
                    cli,
                    "--base-dir",
                    str(base),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--no-browser",
                    "--auto-bootstrap-project-from-cwd",
                    str(project),
                ],
                env=env,
                cwd=project,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                for _ in range(120):
                    if proc.poll() is not None:
                        raise RuntimeError("T3 exited early")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            break
                    except OSError:
                        time.sleep(0.25)
                else:
                    raise RuntimeError("T3 start timed out")
                time.sleep(3)
                yield
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=20)

        def read(sid):
            def view(*flags):
                response = call("show", sid, *flags)
                if (
                    response["thread"]["threadId"] != sid
                    or response["thread"]["status"] != "completed"
                ):
                    raise RuntimeError("thread not complete")
                return [
                    {"role": m["role"], "text": m["text"]} for m in response["messages"]
                ]

            result = dict(messages=view(), latest=view("--messages", "1"))
            print(result, flush=True)
            return result

        rows = []
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with running():
                for case, (prompt, source) in TESTS.items():
                    server.calls = []
                    server.reply = source
                    data = call(
                        "start",
                        str(project),
                        prompt,
                        "--wait",
                        "--title",
                        "Fixture",
                        "--provider",
                        "codex",
                        "--model",
                        args.model,
                    )
                    if data["status"] != "completed" or server.calls != [[]]:
                        raise RuntimeError((case, server.calls))
                    sid = data["threadId"]
                    rows.append(
                        dict(
                            case=case,
                            session=sid,
                            source=source,
                            output=data["reply"],
                            before=read(sid),
                        )
                    )
                for row in rows:
                    row["delayed"] = read(row["session"])
            with running():
                for row in rows:
                    sid = row["session"]
                    row["after"] = read(sid)
                    server.calls = []
                    server.reply = "done"
                    data = call("send", sid, "Review your previous answer.", "--wait")
                    if (
                        data["threadId"] != sid
                        or data["reply"] != "done"
                        or len(server.calls) != 1
                    ):
                        raise RuntimeError(("unexpected response", data, server.calls))
                    row["replayed"] = server.calls[0]

                    def intact(view):
                        replies = [
                            m["text"]
                            for m in view["messages"]
                            if m["role"] == "assistant"
                        ]
                        return replies == [row["output"]]

                    row["resume_exact"] = row["replayed"] == [row["output"]]
                    row["view_exact"] = all(
                        intact(row[field]) for field in ["before", "delayed", "after"]
                    )
                    row["passed"] = (
                        row["source"] == row["output"]
                        and row["resume_exact"]
                        and row["view_exact"]
                    )
                    print(row, flush=True)
        finally:
            server.shutdown()
        version = subprocess.check_output(
            [cli, "--version"], env=env, cwd=project, text=True
        ).strip()
        args.out.write_text(
            json.dumps(
                dict(agent="t3", version=version, reused_ids=args.reuse_ids, rows=rows),
                indent=2,
            )
            + "\n"
        )
        return int(any(not r["passed"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
