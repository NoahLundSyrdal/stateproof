"""Run an explicit offline mock transport for direct Python and Node commands."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import sys
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from .watch_http import READS, WRITES, _route, _unique


def _rules(args, salt):
    if args.dedupe_header and args.dedupe_header.lower() != "idempotency-key":
        raise ValueError("Offline mode supports only Idempotency-Key")
    if not args.responses:
        return None
    data = json.loads(
        args.responses.read_text(encoding="utf-8"), object_pairs_hook=_unique
    )
    if not isinstance(data, dict) or not data:
        raise ValueError("Expected a nonempty object of METHOD URL responses")
    table = {}
    for label, spec in data.items():
        method, _, url = label.partition(" ")
        parsed = urlsplit(url)
        if (
            method not in READS | WRITES
            or parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "Use METHOD https://host/path without user info, query or fragment"
            )
        route = _route(method, spec, args.dedupe_header)
        if route.header and route.header.lower() != "idempotency-key":
            raise ValueError("Offline mode supports only Idempotency-Key")
        name = parsed.hostname.encode("idna").decode("ascii")
        host = f"[{name}]" if ":" in name else name
        if parsed.port and parsed.port != (443 if parsed.scheme == "https" else 80):
            host += f":{parsed.port}"
        origin = f"{parsed.scheme}://{host}"
        path = hmac.new(
            salt.encode(), (parsed.path or "/").encode(), hashlib.sha256
        ).hexdigest()
        if (method, origin, path) in table:
            raise ValueError("Duplicate offline route")
        table[method, origin, path] = route
    return table


def _asset(name, folder):
    target = folder / name
    target.write_bytes(files("stateproof_kit").joinpath(name).read_bytes())
    return str(target)


class Offline:
    def __init__(self, args):
        self.salt = secrets.token_hex(32)
        self.rules = _rules(args, self.salt)
        self.routes = {}
        self.header = args.dedupe_header

    def launch(self, command, folder, env, phase):
        self.inbox = folder / ("offline-" + phase)
        self.inbox.mkdir()
        env.update(STATEPROOF_MOCK_DIR=str(self.inbox), STATEPROOF_MOCK_SALT=self.salt)
        exe = Path(command[0]).name
        if phase.endswith("verifier"):
            pass
        elif (
            len(command) > 1
            and re.fullmatch(r"python(?:[0-9.]+)?", exe)
            and (
                command[1].endswith(".py") or (command[1] == "-m" and len(command) > 2)
            )
        ):
            command = [command[0], _asset("watch_mock.py", self.inbox), *command[1:]]
        elif (
            exe in ("node", "nodejs")
            and len(command) > 1
            and command[1].endswith((".js", ".mjs", ".cjs"))
        ):
            command = [
                command[0],
                "--require",
                _asset("watch_fetch.cjs", self.inbox),
                *command[1:],
            ]
        else:
            raise ValueError(
                "Use a direct python3 agent.py, python3 -m module or node agent.js command in offline mode"
            )
        if sys.platform == "darwin":
            return [
                "/usr/bin/sandbox-exec",
                "-p",
                "(version 1)(allow default)(deny network*)",
                *command,
            ]
        if sys.platform == "linux":
            return [
                sys.executable,
                "-I",
                "-S",
                _asset("watch_offline.py", self.inbox),
                *command,
            ]
        raise ValueError("Offline mode needs macOS or Linux with libseccomp2")

    def poll(self):
        for path in sorted(
            self.inbox.glob("*.request"), key=lambda p: p.stat().st_mtime_ns
        ):
            request = json.loads(path.read_bytes())
            path.unlink()
            if request.get("unmocked"):
                raise RuntimeError(
                    "An unsupported Python network call was blocked. Coverage is incomplete."
                )
            if request.get("blocked"):
                raise RuntimeError(
                    "Unsupported offline request. Use buffered HTTP requests up to 1 MiB."
                )
            method, origin, pathname = (
                request[k] for k in ("method", "origin", "path")
            )
            if method not in WRITES | READS or not re.fullmatch(
                r"https?://[a-zA-Z0-9._:\[\]-]+", origin
            ):
                raise RuntimeError("Unsupported HTTP origin or method in offline mode.")
            route_id = (method, origin, pathname)
            number = self.routes.setdefault(route_id, len(self.routes) + 1)
            step = f"{method} {origin} · route {number}"
            api = self.simulator
            print(f"  {api.phase}   {step}", flush=True)
            route = (
                self.rules.get(route_id)
                if self.rules is not None
                else _route(method, {}, self.header)
            )
            if route is None:
                api.trial["events"].append(
                    {"worker": api.phase, "event": "missing fixture", "step": step}
                )
                raise RuntimeError("No matching --responses entry for " + step)
            if route.effect:
                signature = (request["target"], request["body"], request["kind"])
                key = request["key"] if route.header else None

                def reply(index, body=route.body):
                    if body is not None:
                        return body
                    return json.dumps({"ok": True, "id": f"sp_{index:06d}"}).encode()

                try:
                    body, hold = api.record(
                        origin, f"{method} route {number}", signature, key, reply
                    )
                except ValueError:
                    raise RuntimeError(
                        "Conflicting simulated write in offline mode."
                    ) from None
                if hold:
                    return
            else:
                api.trial["events"].append(
                    {
                        "worker": api.phase,
                        "event": "no write",
                        "step": step,
                        "status": route.status,
                    }
                )
                body = route.body
                if body is None:
                    body = json.dumps({"ok": route.status < 400}).encode()
            if method == "HEAD":
                body = b""
            result = {
                "status": route.status,
                "type": route.content_type,
                "body": base64.b64encode(body).decode(),
            }
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(result), encoding="utf-8")
            tmp.rename(path.with_suffix(".reply"))
