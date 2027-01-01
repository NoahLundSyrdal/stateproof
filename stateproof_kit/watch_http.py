"""Describe generic, local HTTP services without writing provider adapters."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs

WRITES = {"POST", "PUT", "PATCH", "DELETE"}
READS = {"GET", "HEAD", "OPTIONS"}


def _header(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Expected an idempotency header name")
    if name.lower() in {"authorization", "proxy-authorization", "cookie", "x-api-key"}:
        raise ValueError("Use an operation key, not a credential header")
    return name


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate field in HTTP fixture")
        result[key] = value
    return result


@dataclass(frozen=True)
class Route:
    status: int
    body: bytes | None
    content_type: str
    effect: bool
    header: str | None


def _route(method, spec, header):
    if not isinstance(spec, dict) or spec.keys() - {
        "json",
        "text",
        "status",
        "effect",
        "idempotency_header",
    }:
        raise ValueError("Unknown HTTP fixture options")
    status = spec.get("status", 200)
    if type(status) is not int or not (200 <= status < 300 or 400 <= status < 600):
        raise ValueError("Use a 2xx, 4xx or 5xx HTTP fixture status")
    effect = spec.get("effect", method in WRITES and status < 300)
    if type(effect) is not bool or (effect and (method not in WRITES or status >= 300)):
        raise ValueError("Only successful write methods can have an effect")
    if "idempotency_header" in spec:
        header = _header(spec["idempotency_header"])
        if not effect:
            raise ValueError("Only a write can declare an idempotency header")
    content_type = "application/json"
    body = None
    if "text" in spec:
        if not isinstance(spec["text"], str) or "json" in spec:
            raise ValueError("Use one text string or JSON response")
        body = spec["text"].encode()
        content_type = "text/plain; charset=utf-8"
    elif "json" in spec:
        body = json.dumps(spec["json"], allow_nan=False).encode()
    if status in (204, 205):
        if body is not None:
            raise ValueError("Empty HTTP statuses cannot have response bodies")
        body = b""
    return Route(status, body, content_type, effect, header if effect else None)


def services(args):
    """Map each test setting to a strict route table or a catch-all service."""
    header = args.dedupe_header
    if header is not None:
        if not args.endpoints and not args.offline:
            raise ValueError("--dedupe-header requires --api or --auto")
        _header(header)
    endpoints = {}
    taken = {
        "PATH",
        "TMPDIR",
        "HOME",
        "NO_PROXY",
        "LANG",
        "LC_ALL",
        "TZ",
        "PYTHONDONTWRITEBYTECODE",
        "STRIPE",
        "RESEND",
        *(name.upper() for name in args.env),
    }
    if args.stripe:
        taken.update({"STRIPE_API_BASE", "STRIPE_API_KEY", "STRIPE_SECRET_KEY"})
    if args.resend:
        taken.update({"RESEND_API_URL", "RESEND_BASE_URL", "RESEND_API_KEY"})
    for entry in args.endpoints:
        name, sep, filename = entry.partition("=")
        if (
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
            or name.upper() in taken
            or name in endpoints
        ):
            raise ValueError(
                "Use --api NAME or NAME=fixture.json with a distinct base URL variable"
            )
        if not sep:
            endpoints[name] = None
            continue
        data = json.loads(
            Path(filename).read_text(encoding="utf-8"), object_pairs_hook=_unique
        )
        if not isinstance(data, dict) or not data:
            raise ValueError(
                "HTTP fixture must be a nonempty object of 'METHOD /path' rules"
            )
        rules = {}
        for label, spec in data.items():
            method, _, path = label.partition(" ")
            if method not in WRITES | READS or not re.fullmatch(r"/[^\s?#]*", path):
                raise ValueError(
                    "Use 'METHOD /path' without a query string in HTTP fixtures"
                )
            rules[method, path] = _route(method, spec, header)
        endpoints[name] = rules
    return endpoints


def request_signature(method, target, kind, raw):
    """Compare requests without including raw data or digests in the report."""
    if raw and (kind == "application/json" or kind.endswith("+json")):
        data = json.loads(raw, object_pairs_hook=_unique)
        raw = json.dumps(data, sort_keys=True, allow_nan=False).encode()
    elif kind == "application/x-www-form-urlencoded":
        data = parse_qs(raw.decode(), keep_blank_values=True, errors="strict")
        raw = json.dumps(data, sort_keys=True).encode()
    digest = hashlib.sha256(json.dumps([method, target, kind]).encode())
    digest.update(raw)
    return digest.digest()


def handle(handler, path, raw):
    server = handler.server
    api = server.api
    method = handler.command
    if server.rules is None:
        route = _route(method, {}, server.header)
    else:
        route = server.rules.get((method, path))
        if route is None:
            raise ValueError("Unmatched fixture route")
    if route.effect:
        signature = request_signature(
            method, handler.path, handler.headers.get_content_type(), raw
        )
        key = handler.headers.get(route.header) if route.header else None

        def reply(number):
            if route.body is not None:
                return route.body
            return json.dumps({"ok": True, "id": f"sp_{number:06d}"}).encode()

        body, hold = api.record(server.name, method, signature, key, reply)
        if hold:
            api.release.wait()
            return
    else:
        body = route.body
        if body is None:
            body = b'{"ok":false}' if route.status >= 400 else b'{"ok":true}'
    handler.send_body(route.status, route.content_type, body)
