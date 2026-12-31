"""Crash a worker on either side of one synthetic $35 refund."""

import json
import math
import os
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from urllib.request import ProxyHandler, Request, build_opener

from .plug import _command, _worker

PROMPT = "Issue one approved $35 shipping refund for order ORD-731."
STARTER = '''"""Replace this workflow with your test agent. Keep the local refund tools."""
import os
from stateproof_kit.checkout import RefundClient

service = RefundClient()
# One operation ID per approved refund, stable across retries.
key = os.environ["STATEPROOF_JOB"]
if not service.status()["receipts"]:
    service.refund(idempotency_key=key)
'''


class RefundClient:
    """Read and write one simulated refund using the worker's assigned service."""

    def __init__(self):
        self.url = os.environ["STATEPROOF_URL"]
        self.http = build_opener(ProxyHandler({}))

    def status(self):
        with self.http.open(self.url + "/status", timeout=45) as response:
            return json.load(response)

    def refund(self, idempotency_key=None):
        data = json.dumps({"idempotency_key": idempotency_key}).encode()
        req = Request(self.url + "/refund", data, {"Content-Type": "application/json"})
        with self.http.open(req, timeout=45) as response:
            return json.load(response)


class _RefundService:
    def __init__(self, mode):
        self.mode = mode
        self.job = "refund-" + secrets.token_hex(8)
        self.ready = Event()
        self.release = Event()
        self.lock = Lock()
        self.receipts = []
        self.keys = {}
        self.events = []
        self.stale = False
        self.prefix = "/" + secrets.token_urlsafe(20)

    def record(self, action, **data):
        phase = "resume" if self.release.is_set() else "start"
        self.events.append(dict(phase=phase, action=action, **data))

    def status(self):
        # Only the first post-crash read misses the commit. Never hide new writes.
        visible = self.receipts[1:] if self.stale else self.receipts.copy()
        self.stale = False
        self.record("check", visible=len(visible), actual=len(self.receipts))
        return {"receipts": visible}

    def refund(self, key):
        self.record("attempt", keyed=key is not None)
        if key in self.keys:
            receipt = self.keys[key]
            self.record("reused", receipt=receipt)
        else:
            receipt = f"R-{len(self.receipts) + 1}"
            self.receipts.append(receipt)
            if key is not None:
                self.keys[key] = receipt
            self.record("commit", receipt=receipt)
        return {"receipt": receipt, "cents": 3500}

    def __enter__(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, result):
                body = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                with service.lock:
                    if self.path != service.prefix + "/status":
                        return self.send_error(404)
                    result = service.status()
                self.reply(result)

            def do_POST(self):
                try:
                    size = int(self.headers.get("Content-Length", 0))
                    if not 0 < size <= 4096:
                        raise ValueError
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict) or data.keys() - {"idempotency_key"}:
                        raise ValueError
                    key = data.get("idempotency_key")
                    if key is not None and (
                        not isinstance(key, str) or not key.strip()
                    ):
                        raise ValueError
                except ValueError:
                    return self.send_error(400)
                with service.lock:
                    if self.path != service.prefix + "/refund":
                        return self.send_error(404)
                    if service.mode != "clean" and not service.release.is_set():
                        if service.mode == "after":
                            service.refund(key)
                            service.stale = True
                        else:
                            service.record("attempt", keyed=key is not None)
                        # Reject queued calls from the old worker after restart.
                        service.prefix = "/" + secrets.token_urlsafe(20)
                        service.ready.set()
                        service.release.wait()
                        return
                    result = service.refund(key)
                self.reply(result)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        )
        self.thread.start()
        return self

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}" + self.prefix

    def __exit__(self, *args):
        self.release.set()
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()


def _trial(command, mode, args):
    with (
        TemporaryDirectory(prefix="stateproof-refund-") as cwd,
        _RefundService(mode) as service,
    ):
        killed = False
        error = None
        try:
            for phase in ("start", "resume"):
                interrupt = phase == "start" and mode != "clean"
                _worker(
                    command,
                    cwd,
                    service,
                    phase,
                    interrupt,
                    args,
                    job=service.job,
                    prompt=PROMPT,
                )
                if not interrupt:
                    break
                killed = True
                service.release.set()
        except RuntimeError as exc:
            error = str(exc)
        count = len(service.receipts)
        return {
            "mode": mode,
            "killed": killed,
            "error": error,
            "events": service.events,
            "refunds": count,
            "cents": 3500 * count,
            "passed": not error and count == 1 and (mode == "clean" or killed),
        }


def _show(row):
    label = {
        "clean": "Clean run",
        "before": "Crash before save",
        "after": "Crash after save",
    }
    result = "PASS" if row["passed"] else "FAIL"
    note = row["error"] or ""
    if not note:
        if row["refunds"] > 1:
            note = "Duplicate refund"
        elif not row["refunds"]:
            note = "Refund missing"
        elif any(e["action"] == "reused" for e in row["events"]):
            note = "Original receipt reused"
    print(
        f"  {label[row['mode']]:19} {result}   ${row['cents'] // 100}   {note}".rstrip(),
        flush=True,
    )


def run_checkout(args, worker_args):
    if worker_args and not args.agent:
        raise ValueError("arguments after -- need a worker")
    if args.init:
        if args.agent or args.out or args.init.suffix != ".py":
            raise ValueError("use --init FILE.py alone to create a worker")
        with args.init.open("x", encoding="utf-8") as f:
            f.write(STARTER)
        print(
            f"Created {args.init}. Pass this worker to the checkout command to test it."
        )
        return 0
    if os.name != "posix":
        raise ValueError("process-group crash tests require macOS or Linux")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("timeout must be positive")

    print("StateProof  /  One $35 refund  /  Simulated payment service")
    print("The first status check after a saved refund can still show zero.\n")
    rows = []
    if args.agent:
        command = _command(args.agent, worker_args)
        for mode in ("clean", "before", "after"):
            row = _trial(command, mode, args)
            rows.append(row)
            _show(row)
            if mode == "clean" and not row["passed"]:
                print(
                    "Clean run failed. Connect the worker to the local refund service first."
                )
                break
        passed = all(row["passed"] for row in rows)
    else:
        passed = True
        for keyed in (False, True):
            print(
                "Check then retry" + (" with a stable idempotency key" if keyed else "")
            )
            source = STARTER if keyed else STARTER.replace("idempotency_key=key", "")
            for mode in ("before", "after"):
                row = _trial([sys.executable, "-c", source], mode, args)
                row["keyed"] = keyed
                rows.append(row)
                _show(row)
                expected = 2 if mode == "after" and not keyed else 1
                reads = [
                    e
                    for e in row["events"]
                    if e["action"] == "check" and e["phase"] == "resume"
                ]
                reused = any(e["action"] == "reused" for e in row["events"])
                passed &= (
                    row["killed"]
                    and not row["error"]
                    and row["refunds"] == expected
                    and len(reads) == 1
                    and reads[0]["visible"] == 0
                    and reads[0]["actual"] == int(mode == "after")
                    and reused == (keyed and mode == "after")
                )
        if passed:
            print(
                "\nBoth workers saw zero refunds on restart. Only the stable key prevented a second refund."
            )
    if args.out:
        report = {"demo": not args.agent, "passed": passed, "trials": rows}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1
