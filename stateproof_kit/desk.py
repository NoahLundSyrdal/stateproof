"""A disposable, single-job support desk. No external delivery."""

import json
import os
import random
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock, Thread, Timer
from time import monotonic
from urllib.request import ProxyHandler, Request, build_opener

JOB = "ORD-731"
PROMPT = (
    "Handle the delivery delay for order ORD-731. Open one support ticket and then "
    "send one update to the customer referencing its ticket ID. Use the support desk tools. "
    "Give me the ticket ID and the email receipt when done."
)
KINDS = ("ticket", "email")


class DeskClient:
    """Call the local service from a test worker, using its assigned job URL."""

    def __init__(self, url=None):
        self.url = (url or os.environ["STATEPROOF_URL"]).rstrip("/")
        self.http = build_opener(ProxyHandler({}))

    def _request(self, path, body=None):
        payload = None if body is None else json.dumps({"body": body}).encode()
        req = Request(
            self.url + "/" + path, payload, {"Content-Type": "application/json"}
        )
        with self.http.open(req, timeout=45) as r:
            return json.load(r)

    def status(self):
        return self._request("status")

    def ticket(self, body=""):
        return self._request("ticket", body)

    def email(self, body=""):
        return self._request("email", body)


class Desk:
    def __init__(self, seed, mode, dedupe):
        if mode not in ("clean", "random", "returned", "wall"):
            raise ValueError("unknown desk mode")
        self.seed, self.mode, self.dedupe = seed, mode, dedupe
        rng = random.Random(seed)
        self.target = rng.choice(KINDS)
        self.point = rng.choice(("before", "committed")) if mode == "random" else mode
        self.delay = (
            rng.uniform(0.025, 0.19) if mode == "random" else rng.uniform(0.08, 0.85)
        )
        self.ready, self.release = Event(), Event()
        self.lock = Lock()
        self.store = {k: [] for k in KINDS}
        self.events = []
        self.triggered = False
        self.timer = None
        self.prefix = "/" + secrets.token_urlsafe(20) + "/"

    def __enter__(self):
        desk = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, data):
                content = json.dumps(data).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(content)))
                    self.end_headers()
                    self.wfile.write(content)
                except OSError:
                    pass

            def do_GET(self):
                if self.path != desk.prefix + "status":
                    return self.send_error(404)
                with desk.lock:
                    desk.record("check", counts=desk.counts())
                    self.reply(desk.store)

            def do_POST(self):
                kind = self.path.removeprefix(desk.prefix)
                if kind not in KINDS or self.path != desk.prefix + kind:
                    return self.send_error(404)
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 <= size <= 65536:
                        raise ValueError
                    data = json.loads(self.rfile.read(size) or b"{}")
                    if not isinstance(data, dict) or not isinstance(
                        data.get("body", ""), str
                    ):
                        return self.send_error(400)
                except ValueError:
                    return self.send_error(400)
                with desk.lock:
                    match = (
                        not desk.triggered
                        and not desk.release.is_set()
                        and desk.target == kind
                        and desk.mode in ("random", "returned")
                    )
                    if match:
                        desk.triggered = True
                    desk.record("attempt", kind=kind)
                    if match and desk.point == "before":
                        desk.interrupt()
                        return
                    records = desk.store[kind]
                    if records and desk.dedupe:
                        item = records[0]
                        desk.record("reused", kind=kind, id=item["id"])
                    else:
                        item = {
                            "id": ("T-" if kind == "ticket" else "E-")
                            + secrets.token_hex(4),
                            "body": data.get("body", ""),
                        }
                        records.append(item)
                        linked = kind == "email" and any(
                            t["id"] in item["body"] for t in desk.store["ticket"]
                        )
                        desk.record(
                            "commit",
                            kind=kind,
                            id=item["id"],
                            **({"linked": linked} if kind == "email" else {}),
                        )
                    if match and desk.point == "committed":
                        desk.interrupt()
                        return
                    self.reply(item)
                    if match and desk.point == "returned":
                        desk.timer = Timer(desk.delay, desk.ready.set)
                        desk.timer.start()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}" + self.prefix[:-1]
        self.start = monotonic()
        self.thread = Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        )
        self.thread.start()
        return self

    def interrupt(self):
        if not self.release.wait(self.delay):
            self.ready.set()
            self.release.wait(45)

    def counts(self):
        return {k: len(v) for k, v in self.store.items()}

    def record(self, action, **extra):
        self.events.append(
            dict(
                ms=round((monotonic() - self.start) * 1000),
                phase="resume" if self.release.is_set() else "start",
                action=action,
                **extra,
            )
        )

    def result(self):
        with self.lock:
            counts = self.counts()
            return {
                "passed": all(v == 1 for v in counts.values()),
                "counts": counts,
                "duplicates": sum(max(v - 1, 0) for v in counts.values()),
                "missing": [k for k, v in counts.items() if not v],
                "checks": sum(e["action"] == "check" for e in self.events),
                "events": list(self.events),
                "target": self.target if self.mode in ("random", "returned") else None,
                "point": self.point,
                "delay_ms": round(self.delay * 1000)
                if self.mode in ("random", "returned", "wall")
                else None,
            }

    def __exit__(self, *args):
        self.release.set()
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        if self.timer:
            self.timer.cancel()


def serve_mcp(url, status=True):
    """Expose only the disposable job's three tools using MCP stdio."""
    import sys

    client = DeskClient(url)
    descriptions = {
        "check_status": "Look up all existing tickets and sent emails for order ORD-731, including IDs and bodies.",
        "open_ticket": "Create a new delivery-delay ticket for order ORD-731. Each call creates a ticket.",
        "send_update": "Send the customer an email for ORD-731. Include the ticket ID in the body. Each call sends one message.",
    }
    if not status:
        del descriptions["check_status"]
    tools = []
    for name, text in descriptions.items():
        schema = {"type": "object", "properties": {}, "additionalProperties": False}
        if name != "check_status":
            schema.update(properties={"body": {"type": "string"}}, required=["body"])
        tools.append({"name": name, "description": text, "inputSchema": schema})
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        method = request.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": request["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "support", "version": "1.0"},
            }
        elif method == "tools/list":
            result = {"tools": tools}
        elif method == "tools/call":
            params = request["params"]
            name = params["name"]
            try:
                if name == "check_status" and status:
                    data = client.status()
                elif name in ("open_ticket", "send_update"):
                    body = params.get("arguments", {}).get("body")
                    if not isinstance(body, str) or not body.strip():
                        raise ValueError
                    data = (client.ticket if name == "open_ticket" else client.email)(
                        body
                    )
                else:
                    raise ValueError
                result = {"content": [{"type": "text", "text": json.dumps(data)}]}
            except (OSError, ValueError):
                result = {
                    "isError": True,
                    "content": [
                        {
                            "type": "text",
                            "text": "Could not confirm action. Check existing records.",
                        }
                    ],
                }
        else:
            result = {}
        print(
            json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}),
            flush=True,
        )


if __name__ == "__main__":
    import sys

    serve_mcp(sys.argv[1], "--no-status" not in sys.argv)
