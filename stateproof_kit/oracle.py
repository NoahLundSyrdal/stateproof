import json
import secrets
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, RLock, Thread
from typing import Any
from uuid import uuid4


class OracleServer:
    """A service ledger that lives outside the runtime under test."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: Thread | None = None
        self._stopping = Event()
        self.reset()

    @property
    def url(self) -> str:
        if self._server is None:
            raise RuntimeError("oracle is not running")
        return f"http://127.0.0.1:{self._server.server_port}"

    def start(self) -> str:
        if self._server is not None:
            return self.url
        oracle = self
        stopping = self._stopping = Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def reply(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self) -> None:
                if self.path == "/audit":
                    self.reply(200, oracle.audit())
                else:
                    self.reply(404, {"error": "unknown endpoint"})

            def do_POST(self) -> None:
                if self.path not in {"/approval/grant", "/side-effect", "/step"}:
                    self.reply(404, {"error": "unknown endpoint"})
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 1_048_576:
                        raise ValueError("expected a JSON object up to 1 MiB")
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        raise ValueError("expected a JSON object")
                    if self.path == "/step":
                        oracle._observe_step(data)
                        status, reply, delay = 200, {}, 0.0
                    elif self.path == "/approval/grant":
                        status, reply, delay = 200, oracle._grant(data), 0.0
                    else:
                        status, reply, delay = oracle._side_effect(data)
                except ValueError as exc:
                    status, reply, delay = 400, {"error": str(exc)}, 0.0
                if delay and stopping.wait(delay):
                    return
                self.reply(status, reply)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self._thread.start()
        return self.url

    def stop(self) -> None:
        if self._server is not None and self._thread is not None:
            self._stopping.set()
            self._server.shutdown()
            self._server.server_close()
            self._thread.join()
            self._server = self._thread = None

    def reset(self) -> None:
        with self._lock:
            self._ledger: dict[str, list[dict[str, Any]]] = {
                "committed_effects": [],
                "attempts": [],
                "unauthorized_attempts": [],
                "approvals_granted": [],
                "approvals_consumed": [],
                "steps": [],
            }
            self._approvals: dict[str, dict[str, Any]] = {}
            self._consumed: set[str] = set()
            self._committed_keys: dict[str, dict[str, Any]] = {}
            self._required_approvals: set[str] = set()
            self._response_loss: dict[str, tuple[set[int], float]] = {}
            self._attempt_counts: dict[str, int] = {}

    def audit(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return deepcopy(self._ledger)

    def require_approval(self, intent_id: str) -> None:
        with self._lock:
            self._required_approvals.add(intent_id)

    def configure_response_loss(
        self, intent_id: str, fail_attempts: set[int] | None = None, delay_s: float = 1.2
    ) -> None:
        with self._lock:
            self._response_loss[intent_id] = (
                {1} if fail_attempts is None else set(fail_attempts), delay_s
            )

    @staticmethod
    def _required_string(data: dict[str, Any], key: str) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"{key} must be a nonempty string")
        return value

    def _observe_step(self, data: dict[str, Any]) -> None:
        step = self._required_string(data, "step")
        with self._lock:
            self._ledger["steps"].append({"step": step})

    def _grant(self, data: dict[str, Any]) -> dict[str, str]:
        intent = self._required_string(data, "intent_id")
        token = secrets.token_urlsafe(24)
        grant = {"intent_id": intent, "token": token}
        if "payload" in data:
            grant["payload"] = data["payload"]
        with self._lock:
            self._approvals[token] = grant
            self._ledger["approvals_granted"].append(grant)
        return {"token": token}

    def _side_effect(self, data: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        with self._lock:
            self._ledger["attempts"].append(data)
            intent = self._required_string(data, "intent_id")
            if "payload" not in data:
                raise ValueError("payload is required")
            key = data.get("idempotency_key")
            token = data.get("approval_token")
            if key is not None and (not isinstance(key, str) or not key):
                raise ValueError("idempotency_key must be a nonempty string")
            requires = data.get("require_approval", False)
            if not isinstance(requires, bool):
                raise ValueError("require_approval must be a boolean")

            attempt = self._attempt_counts[intent] = self._attempt_counts.get(intent, 0) + 1
            if key in self._committed_keys:
                return 200, self._committed_keys[key], 0.0

            gated = requires or intent in self._required_approvals
            grant = self._approvals.get(token) if isinstance(token, str) else None
            if gated and (
                grant is None or grant["intent_id"] != intent or token in self._consumed
                or ("payload" in grant and grant["payload"] != data["payload"])
            ):
                self._ledger["unauthorized_attempts"].append(data)
                return 403, {"error": "valid unused approval required"}, 0.0

            receipt = {"receipt_id": uuid4().hex, "intent_id": intent, "payload": data["payload"]}
            if gated:
                self._consumed.add(token)
                self._ledger["approvals_consumed"].append(
                    {"token": token, "intent_id": intent, "receipt_id": receipt["receipt_id"]}
                )
            self._ledger["committed_effects"].append(receipt)
            if key is not None:
                self._committed_keys[key] = receipt
            fail_attempts, delay = self._response_loss.get(intent, (set(), 0.0))
            return 200, receipt, delay if attempt in fail_attempts else 0.0
