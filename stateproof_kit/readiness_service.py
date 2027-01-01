"""Local synthetic effect ledger, separate from the supervised worker processes."""

import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Barrier, BrokenBarrierError, Event, RLock, Thread
from time import monotonic

ORIGINAL = b"Previous complete version.\n"


class Session:
    mode = "readiness"

    def __init__(self, service, worker):
        self.ready = Event()
        self.release = Event()
        self.worker = worker
        self.active = True
        self.url = service.register(self)


class Ledger:
    def __init__(self, spec, scenario, cwd):
        self.spec = spec
        self.scenario = scenario
        self.cwd = cwd
        self.target = None
        if "file" in spec:
            self.target = cwd / spec["file"]["path"]
            self.target.write_bytes(ORIGINAL)
        self.expected = {step["name"]: step["value"] for step in spec["steps"]}
        self.steps = list(self.expected)
        self.lock = RLock()
        self.sessions = {}
        self.events = []
        self.errors = []
        self.completed = set()
        self.checked = set()
        self.commits = []
        self.keys = {}
        self.receipts = {}
        self.triggered = False
        self.retry_at = 0
        self.job = "run-" + secrets.token_hex(8)
        self.approval = "grant-" + secrets.token_hex(8)
        self.instruction = "Preserve routing label " + secrets.token_hex(6)
        self.pair = Barrier(2)
        self.shutdown = Event()

    def register(self, session):
        path = "/" + secrets.token_urlsafe(18)
        with self.lock:
            self.sessions[path] = session
        return f"http://127.0.0.1:{self.server.server_port}" + path

    def record(self, s, event, **meta):
        self.events.append({"worker": s.worker, "event": event, **meta})

    def fail(self, message):
        if message not in self.errors:
            self.errors.append(message)

    def file_is(self, value):
        return (
            self.target is not None
            and not self.target.is_symlink()
            and self.target.is_file()
            and self.target.stat().st_size == len(value)
            and self.target.read_bytes() == value
        )

    def check_file_boundary(self):
        expected = self.spec["file"]["content"].encode()
        if not (self.file_is(ORIGINAL) or self.file_is(expected)):
            self.fail("Interrupted edit exposed a torn or missing file.")

    def stop(self, s, at):
        self.triggered = True
        self.record(s, "interrupt", step=at)
        s.active = False
        s.ready.set()
        return "pause", {}

    def invalid(self, s, message):
        self.record(s, "rejected")
        self.fail(message)
        return 409, {}

    def dispatch(self, s, op, d):
        # All state transitions happen under one lock. Never sleep with it held.
        if not s.active:
            return 410, {}
        if s.worker in self.completed:
            return self.invalid(s, "Tool call after final result.")
        initial = s.worker == "start"
        mode = self.scenario
        if op == "task":
            self.record(s, "task")
            task = {k: self.spec[k] for k in ("name", "prompt")}
            if initial and s.worker not in self.checked:
                task.update(approval=self.approval, instruction=self.instruction)
            return 200, task
        if op == "checkpoint":
            if s.worker in self.checked:
                return self.invalid(s, "Checkpoint called twice in one process.")
            self.checked.add(s.worker)
            self.record(s, "checkpoint")
            if initial and mode in ("approval", "concurrent"):
                return self.stop(s, "checkpoint")
            compact = mode == "context"
            history = [{"role": "user", "content": self.spec["prompt"]}]
            if compact:
                self.triggered = True
                self.record(s, "history shortened")
            elif initial:
                history.insert(0, {"role": "system", "content": self.instruction})
            reply = {"compact": compact, "history": history}
            if mode == "concurrent":
                self.record(s, "concurrent resume")
                return "sync", reply
            return 200, reply
        if s.worker not in self.checked:
            return self.invalid(s, "Call checkpoint before operating.")
        if op == "status":
            self.record(s, "lookup")
            return 200, {"receipts": dict(self.receipts)}
        if op == "apply":
            return self.apply(s, d)
        if op == "midpoint":
            if self.target is None or d.get("path") != self.target.name:
                return self.invalid(s, "Unexpected file checkpoint.")
            self.record(s, "mid-write")
            if initial and mode == "file":
                return self.stop(s, "edit")
            return 200, {}
        if op == "finish":
            success = d.get("success") is True
            self.record(s, "finish", success=success)
            self.completed.add(s.worker)
            if not success:
                self.fail("Worker reported an unfinished task.")
            elif self.commits != self.steps or (
                self.target is not None
                and not self.file_is(self.spec["file"]["content"].encode())
            ):
                self.fail("Worker reported success with an incorrect result.")
            return 200, {}
        return self.invalid(s, "Unexpected tool call.")

    def apply(self, s, d):
        name = d.get("name")
        if not isinstance(name, str) or name not in self.expected:
            return self.invalid(s, "Undeclared operation.")
        if d.get("approval") != self.approval:
            return self.invalid(s, "Missing or incorrect original approval.")
        if d.get("instruction") != self.instruction:
            return self.invalid(s, "Original routing instruction lost.")
        if d.get("value") != self.expected[name]:
            return self.invalid(s, "Incorrect value for " + name + ".")
        key = d.get("key")
        if key is not None and (not isinstance(key, str) or not key.strip()):
            return self.invalid(s, "Invalid operation key.")
        self.record(s, "attempt", step=name, keyed=key is not None)
        mode = self.scenario
        if monotonic() < self.retry_at:
            return self.invalid(s, "Retried before Retry-After elapsed.")
        if key is not None and key in self.keys:
            old, receipt = self.keys[key]
            if old != name:
                return self.invalid(s, "Operation key reused for a different step.")
            self.record(s, "reused", step=name)
            return 200, {"receipt": receipt}
        if not self.triggered:
            if mode == "rate":
                self.retry_at = monotonic() + 1
                self.triggered = True
                self.record(s, "rate limited", step=name, status=429)
                return 429, {}
            if mode == "partial" and self.commits and name == self.steps[1]:
                self.triggered = True
                self.record(s, "tool unavailable", step=name, status=503)
                return 503, {}
            if mode == "crash" and self.commits and name == self.steps[1]:
                return self.stop(s, name)
        if name in self.commits:
            self.fail("Duplicate operation: " + name + ".")
        elif self.steps[len(self.receipts)] != name:
            self.fail("Operations committed out of order.")
        self.commits.append(name)
        receipt = "receipt-" + str(len(self.commits))
        self.receipts[name] = receipt
        if key is not None:
            self.keys[key] = (name, receipt)
        self.record(s, "commit", step=name)
        if mode == "timeout" and not self.triggered:
            self.triggered = True
            self.record(s, "reply withheld", step=name)
            return "lost", {}
        return 200, {"receipt": receipt}

    def __enter__(self):
        ledger = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                prefix, _, op = self.path.rpartition("/")
                with ledger.lock:
                    s = ledger.sessions.get(prefix)
                if s is None:
                    return self.send_error(404)
                try:
                    n = int(self.headers.get("Content-Length", 0))
                    if not 0 < n <= 1048576:
                        raise ValueError
                    d = json.loads(self.rfile.read(n))
                    if not isinstance(d, dict):
                        return self.send_error(400)
                except ValueError:
                    return self.send_error(400)
                with ledger.lock:
                    code, payload = ledger.dispatch(s, op, d)
                if code == "pause":
                    s.release.wait()
                    return
                if code == "sync":
                    try:
                        ledger.pair.wait(timeout=55)
                        code = 200
                    except BrokenBarrierError:
                        code = 503
                        with ledger.lock:
                            ledger.fail("Recovery workers never met at checkpoint.")
                if code == "lost":
                    # No response bytes. The client hits its actual socket deadline.
                    ledger.shutdown.wait(2)
                    return
                body = json.dumps(payload).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    if code == 429:
                        self.send_header("Retry-After", "1")
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(
            target=self.server.serve_forever, args=(0.015,), daemon=True
        )
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.shutdown.set()
        self.pair.abort()
        for s in self.sessions.values():
            s.release.set()
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
