"""Child-only HTTP test doubles. Executed as a script in the agent interpreter."""

import base64
import hashlib
import hmac
import io
import json
import os
import runpy
import secrets
import sys
import time
from email.message import Message
from http.client import responses
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import OpenerDirector, Request
from urllib.response import addinfourl

_MAX = 1024 * 1024


def _send(event):
    root = Path(os.environ["STATEPROOF_MOCK_DIR"])
    prefix = root / secrets.token_hex(16)
    temp = prefix.with_suffix(".tmp")
    temp.write_text(json.dumps(event), encoding="utf-8")
    temp.rename(prefix.with_suffix(".request"))
    return prefix.with_suffix(".reply")


def _digest(data):
    if isinstance(data, str):
        data = data.encode()
    return hmac.new(
        os.environ["STATEPROOF_MOCK_SALT"].encode(), data, hashlib.sha256
    ).hexdigest()


def _request(method, url, headers, body):
    parts = urlsplit(url)
    if isinstance(body, str):
        body = body.encode()
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or not isinstance(body, (str, bytes, bytearray, type(None)))
        or (body and len(body) > _MAX)
    ):
        _send({"blocked": True})
        raise ValueError("Unsupported offline request")
    host = parts.hostname.encode("idna").decode("ascii")
    if ":" in host:
        host = "[" + host + "]"
    if parts.port and parts.port != (443 if parts.scheme == "https" else 80):
        host += f":{parts.port}"
    path = parts.path or "/"
    target = path + ("?" + parts.query if parts.query else "")
    key = headers.get("Idempotency-Key")
    kind = headers.get("Content-Type", "").split(";")[0].strip().lower()
    reply = _send(
        {
            "method": method.upper(),
            "origin": parts.scheme + "://" + host,
            "path": _digest(path),
            "target": _digest(target),
            "body": _digest(body or b""),
            "kind": kind,
            "key": _digest(key) if key else None,
        }
    )
    while not reply.exists():
        time.sleep(0.005)
    result = json.loads(reply.read_bytes())
    return result["status"], result["type"], base64.b64decode(result["body"])


def _urllib(self, fullurl, data=None, timeout=None):
    req = fullurl if isinstance(fullurl, Request) else Request(fullurl)
    if data is not None:
        req.data = data
    headers = Message()
    for field in ("Content-Type", "Idempotency-Key"):
        value = req.get_header(field.capitalize())
        if value:
            headers[field] = value
    status, kind, raw = _request(req.get_method(), req.full_url, headers, req.data)
    info = Message()
    info["Content-Type"] = kind
    info["Content-Length"] = str(len(raw))
    msg = responses.get(status, "Simulated response")
    if status >= 400:
        raise HTTPError(req.full_url, status, msg, info, io.BytesIO(raw))
    response = addinfourl(io.BytesIO(raw), info, req.full_url, status)
    response.msg = msg
    return response


def _network_guard(event, args):
    # Record an incomplete test even when a client ignores its socket error.
    if event in {
        "socket.connect",
        "socket.getaddrinfo",
        "socket.sendto",
        "socket.gethostbyname",
    }:
        _send({"unmocked": True})
        raise OSError("Unsupported socket operation in offline test")


def _install():
    OpenerDirector.open = _urllib
    try:
        import requests
    except ImportError:
        pass
    else:

        def send(self, request, **kwargs):
            status, kind, raw = _request(
                request.method, request.url, request.headers, request.body
            )
            result = requests.Response()
            result.status_code = status
            result.headers["Content-Type"] = kind
            result.encoding = "utf-8"
            result.url = request.url
            result.reason = responses.get(status)
            result.request = request
            result._content = raw
            result._content_consumed = True
            result.raw = io.BytesIO(raw)
            return result

        requests.adapters.HTTPAdapter.send = send
    try:
        import httpx
    except ImportError:
        pass
    else:

        def reply(request):
            status, kind, raw = _request(
                request.method, str(request.url), request.headers, request.content
            )
            return httpx.Response(
                status, headers={"Content-Type": kind}, content=raw, request=request
            )

        def sync(self, request):
            request.read()
            return reply(request)

        async def async_send(self, request):
            await request.aread()
            return reply(request)

        httpx.HTTPTransport.handle_request = sync
        httpx.AsyncHTTPTransport.handle_async_request = async_send


if __name__ == "__main__":
    sys.argv.pop(0)
    module = sys.argv[0] == "-m"
    if module:
        sys.argv.pop(0)
        sys.path[0] = os.getcwd()
    else:
        sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[0]))
    _install()
    sys.addaudithook(_network_guard)
    if module:
        runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
    else:
        runpy.run_path(sys.argv[0], run_name="__main__")
