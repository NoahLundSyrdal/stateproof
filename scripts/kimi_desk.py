"""Bedrock Kimi translation for the synthetic Codex support desk only."""

import json
import os
import secrets
import threading
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "moonshotai.kimi-k2.5"
URL = "https://bedrock-mantle.us-east-1.api.aws/v1/chat/completions"


def content(value):
    if isinstance(value, str):
        return value
    return "\n".join(part["text"] for part in value)


def translate(req):
    tools = []
    names = {}
    for tool in req["tools"]:
        ns = tool["name"] if tool["type"] == "namespace" else None
        for fn in tool["tools"] if ns else [tool]:
            name = fn.get("name", "")
            if name.removeprefix("mcp__support__") not in {
                "open_ticket",
                "send_update",
                "check_status",
            }:
                continue
            names[name] = ns
            tools.append(
                {
                    "type": "function",
                    "function": {
                        k: fn[k] for k in ("name", "description", "parameters")
                    },
                }
            )
    if len(tools) not in (2, 3):
        raise ValueError("missing desk tools")
    messages = []
    if req.get("instructions"):
        messages.append({"role": "system", "content": req["instructions"]})
    for item in req["input"]:
        kind = item.get("type", "message")
        if kind == "message":
            role = item["role"]
            messages.append(
                {
                    "role": "system" if role == "developer" else role,
                    "content": content(item["content"]),
                }
            )
        elif kind == "function_call":
            call = {
                "type": "function",
                "id": item["call_id"],
                "function": {"name": item["name"], "arguments": item["arguments"]},
            }
            if messages and messages[-1].get("tool_calls"):
                messages[-1]["tool_calls"].append(call)
            else:
                messages.append(
                    {"role": "assistant", "content": None, "tool_calls": [call]}
                )
        elif kind == "function_call_output":
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": item["call_id"],
                    "content": content(item["output"]),
                }
            )
        elif kind != "reasoning":
            raise ValueError("unexpected input type")
    return {
        "model": MODEL,
        "messages": messages,
        "tools": tools,
        "max_completion_tokens": 2048,
    }, names


def events(answer, names):
    choice = answer["choices"][0]
    if choice["finish_reason"] not in ("stop", "tool_calls"):
        raise ValueError("incomplete model reply")
    msg = choice["message"]
    uid = secrets.token_hex(12)
    result = {"id": "resp_" + uid}
    items = []
    if msg.get("content"):
        items.append(
            {
                "type": "message",
                "role": "assistant",
                "id": "msg_" + uid,
                "content": [{"type": "output_text", "text": msg["content"]}],
            }
        )
    for call in msg.get("tool_calls", []):
        fn = call["function"]
        item = {
            "type": "function_call",
            "id": "fc_" + secrets.token_hex(12),
            "call_id": call["id"],
            "name": fn["name"],
            "arguments": fn["arguments"],
        }
        if ns := names[fn["name"]]:
            item["namespace"] = ns
        items.append(item)
    if not items:
        raise ValueError("empty reply")
    yield {"type": "response.created", "response": result}
    for i, item in enumerate(items):
        yield {"type": "response.output_item.done", "output_index": i, "item": item}
    yield {
        "type": "response.completed",
        "response": {**result, "status": "completed", "output": items},
    }


@contextmanager
def bridge():
    token = os.environ["AWS_BEARER_TOKEN_BEDROCK"]
    prefix = "/" + secrets.token_hex(24)
    stats = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != prefix + "/responses":
                return self.send_error(404)
            try:
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                payload, names = translate(req)
                if len(stats) >= 24:
                    raise ValueError("call limit")
                stats.append({"tools": sorted(names)})
                row = stats[-1]
                request = urllib.request.Request(
                    URL,
                    json.dumps(payload).encode(),
                    {
                        "Authorization": "Bearer " + token,
                        "Content-Type": "application/json",
                    },
                )
                with urllib.request.urlopen(request, timeout=65) as response:
                    answer = json.load(response)
                row["model"] = answer.get("model")
                row["usage"] = answer.get("usage")
                stream = "".join(
                    "data: " + json.dumps(e) + "\n\n" for e in events(answer, names)
                )
            except (ValueError, TypeError, KeyError, IndexError, OSError) as exc:
                print(
                    "Bedrock adapter failed",
                    type(exc).__name__,
                    getattr(exc, "code", None),
                    flush=True,
                )
                return self.send_error(400)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(stream.encode())
            except (BrokenPipeError, ConnectionResetError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{prefix}", stats
        finally:
            server.shutdown()
            thread.join()
