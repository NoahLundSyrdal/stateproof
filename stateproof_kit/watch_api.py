"""Loopback-only payment and email fixtures for unmodified Watch commands."""

import hashlib
import json
import re
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, Thread
from urllib.parse import parse_qs, urlsplit

# A Python script or module runs in its own interpreter. Configure the SDK
# before importing the application. Never edit installed packages or TLS settings.
_STRIPE_RUNNER = """
import importlib.util, os, runpy, sys
sys.argv.pop(0)
module = sys.argv[0] == '-m'
if module:
    sys.argv.pop(0)
else:
    sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[0]))
if importlib.util.find_spec('stripe'):
    import stripe
    base = os.environ['STRIPE_API_BASE']
    stripe.api_base = stripe.DEFAULT_API_BASE = base
    stripe.api_key = os.environ['STRIPE_API_KEY']
    if 'stripe._stripe_client' in sys.modules:
        sys.modules['stripe._stripe_client'].DEFAULT_API_BASE = base
if module:
    runpy.run_module(sys.argv[0], run_name='__main__', alter_sys=True)
else:
    runpy.run_path(sys.argv[0], run_name='__main__')
"""

# path -> provider, operation, receipt prefix
ROUTES = {
    "/v1/charges": ("Stripe", "charge", "ch"),
    "/v1/refunds": ("Stripe", "refund", "re"),
    "/v1/payment_intents": ("Stripe", "payment intent", "pi"),
    "/emails": ("Resend", "email", "em"),
}


def configure(command):
    if (
        len(command) > 1
        and re.fullmatch(r"python(?:[0-9.]+)?", Path(command[0]).name)
        and (command[1].endswith(".py") or (command[1] == "-m" and len(command) > 2))
    ):
        return [command[0], "-c", _STRIPE_RUNNER, *command[1:]]
    return command


def _payload(content_type, raw):
    if content_type == "application/json":
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        return data
    if content_type == "application/x-www-form-urlencoded":
        fields = parse_qs(raw.decode(), keep_blank_values=True, strict_parsing=True)
        return {k: v[0] if len(v) == 1 else v for k, v in fields.items()}
    raise ValueError


def _receipt(path, data, number):
    provider, operation, prefix = ROUTES[path]
    response = {"id": f"{prefix}_test_{number:06d}"}
    if provider == "Resend":
        if not (
            data.get("from")
            and data.get("to")
            and data.get("subject")
            and (data.get("text") or data.get("html"))
        ):
            raise ValueError
        return response
    response.update(
        object=operation.replace(" ", "_"), status="succeeded", livemode=False
    )
    if operation == "refund":
        if not (data.get("charge") or data.get("payment_intent")):
            raise ValueError
    elif not data.get("currency") or not data.get("amount"):
        raise ValueError
    if "amount" in data:
        amount = int(data["amount"])
        if amount <= 0:
            raise ValueError
        response["amount"] = amount
    if operation == "charge":
        response["paid"] = True
    if operation == "payment intent" and str(data.get("confirm")).lower() != "true":
        response["status"] = "requires_confirmation"
    for key in ("currency", "charge", "payment_intent", "metadata"):
        if key in data:
            response[key] = data[key]
    return response


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No URLs, headers, or payloads in output.

    def do_POST(self):
        api = self.server.api
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024 * 1024:
                raise ValueError
            self.connection.settimeout(5)
            data = _payload(self.headers.get_content_type(), self.rfile.read(size))
            result, hold = api.commit(
                urlsplit(self.path).path, data, self.headers.get("Idempotency-Key")
            )
        except (ValueError, TypeError, OSError, OverflowError, RecursionError):
            return self.reject()
        if hold:
            # The runner releases us only after the interrupted process has died.
            api.release.wait()
            return
        self.respond(200, result)

    def do_GET(self):
        api = self.server.api
        with api.lock:
            response = api.receipts.get(urlsplit(self.path).path)
        if response is None:
            return self.reject()
        self.respond(200, response)

    def reject(self):
        self.server.api.invalid.set()
        self.respond(
            400,
            {
                "error": {"message": "Unsupported simulated request."},
                "message": "Unsupported simulated request.",
            },
        )

    do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = reject

    def respond(self, code, data):
        raw = json.dumps(data).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass


class Simulator:
    def __init__(self, args, trial, env):
        self.providers = {
            name
            for name, enabled in (("Stripe", args.stripe), ("Resend", args.resend))
            if enabled
        }
        self.target = args.crash_on
        self.phase = "clean" if trial["scenario"] == "clean" else "start"
        self.trial = trial
        self.lock = Lock()
        self.release = Event()
        self.invalid = Event()
        self.pending = None
        self.effects = []
        self.keys = {}
        self.receipts = {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.api = self
        self.thread = Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        )
        base = f"http://127.0.0.1:{self.server.server_port}"
        if args.stripe:
            env.update(
                STRIPE_API_BASE=base,
                STRIPE_API_KEY="sk_test_stateproof",
                STRIPE_SECRET_KEY="sk_test_stateproof",
            )
        if args.resend:
            env.update(
                RESEND_API_URL=base,
                RESEND_BASE_URL=base,
                RESEND_API_KEY="re_stateproof",
            )
        env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()

    def commit(self, path, data, key):
        if path not in ROUTES or ROUTES[path][0] not in self.providers:
            raise ValueError
        provider, operation, _ = ROUTES[path]
        fingerprint = hashlib.sha256(
            json.dumps(data, sort_keys=True, allow_nan=False).encode()
        ).digest()
        with self.lock:
            phase = self.phase
            if phase == "finished":
                raise ValueError
            event = {"worker": phase, "step": f"{provider} {operation}"}
            if key and (provider, key) in self.keys:
                prior, response = self.keys[provider, key]
                if prior != (path, fingerprint):
                    self.trial["errors"].append(
                        "An idempotency key was reused for a different request."
                    )
                    raise ValueError
                self.trial["events"].append({**event, "event": "receipt reused"})
                return response, False
            number = len(self.effects) + 1
            response = _receipt(path, data, number)
            self.effects.append((path, fingerprint))
            self.receipts[path + "/" + response["id"]] = response
            if key:
                self.keys[provider, key] = ((path, fingerprint), response)
            self.trial["events"].append(
                {**event, "event": "committed", "keyed": bool(key)}
            )
            hold = phase == "start" and number == self.target
            if hold:
                self.pending = f"{provider} {operation} committed, reply withheld"
            return response, hold

    def trigger(self, elapsed):
        with self.lock:
            return self.pending

    def resume(self):
        with self.lock:
            self.phase = "resume"
        self.release.set()

    def finish(self, reference=None):
        with self.lock:
            self.phase = "finished"
            effects = list(self.effects)
        if self.invalid.is_set() or self.trial["errors"]:
            raise RuntimeError(
                "Invalid or unsupported simulated API request. Check the supported routes and idempotency keys."
            )
        if reference is None:
            missing = self.providers - {ROUTES[path][0] for path, _ in effects}
            if missing:
                raise RuntimeError(
                    f"No simulated {' or '.join(sorted(missing))} write. Check the SDK and test base URL."
                )
            if self.target > len(effects):
                raise RuntimeError(
                    "The clean run committed fewer API calls than --crash-on requires."
                )
        elif reference != effects:
            extra = Counter(effects) - Counter(reference)
            missing = Counter(reference) - Counter(effects)
            for changed, label in ((extra, "Unexpected"), (missing, "Missing")):
                for path, signature in changed:
                    provider, operation, _ = ROUTES[path]
                    kind = (
                        "Duplicate"
                        if changed is extra and (path, signature) in reference
                        else label
                    )
                    self.trial["errors"].append(
                        f"{kind} simulated {provider} {operation} after restart."
                    )
            if not extra and not missing:
                self.trial["errors"].append(
                    "Simulated operations committed in a different order."
                )
        return effects
