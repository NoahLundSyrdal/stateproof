import json
from uuid import uuid4
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

TOOL_END = "stateproof-result:"


def _texts(content):
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    yield block["text"]
                elif block.get("type") == "tool_result":
                    yield from _texts(block.get("content"))


def _reply(stage, messages):
    last = messages[-1]
    blocks = last.get("content")
    if last["role"] == "tool" or isinstance(blocks, list) and any(
        isinstance(block, dict) and block.get("type") == "tool_result"
        for block in blocks
    ):
        value = next(text for text in _texts(last["content"]) if text.startswith(TOOL_END))
        return value
    if stage == "pending":
        return encode(stage, {})
    if stage in {"prepare", "finalize"}:
        prefix = f"{TOOL_END}{stage}:"
        for message in reversed(messages[:-1]):
            if message["role"] == "assistant":
                for text in _texts(message["content"]):
                    if text.startswith(prefix):
                        return text
    return None


def encode(stage, result):
    return f"{TOOL_END}{stage}:{json.dumps(result)}"


def decode(stage, text):
    prefix = f"{TOOL_END}{stage}:"
    if not isinstance(text, str) or not text.startswith(prefix):
        raise RuntimeError(f"model did not return a {stage} result")
    return json.loads(text.removeprefix(prefix))


def _openai(body, text):
    message = {"role": "assistant", "content": text}
    if text is None:
        name, = (tool["function"]["name"] for tool in body["tools"])
        message["tool_calls"] = [{
            "id": f"stage-{uuid4().hex}", "type": "function", "function": {"name": name, "arguments": "{}"},
        }]
    return {"id": "stage-reply", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if text is None else "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}


def _anthropic(body, text):
    if text is None:
        name, = (tool["name"] for tool in body["tools"] if tool["name"] == "mcp__stateproof__stage_tool")
        block = {"type": "tool_use", "id": f"toolu_{uuid4().hex}", "name": name, "input": {}}
        stop = "tool_use"
        start = {**block}
        delta = {"type": "input_json_delta", "partial_json": "{}"}
    else:
        block = {"type": "text", "text": text}
        stop = "end_turn"
        start = {"type": "text", "text": ""}
        delta = {"type": "text_delta", "text": text}
    message = {"id": f"msg_{uuid4().hex}", "type": "message", "role": "assistant", "model": body["model"],
               "content": [], "stop_reason": None, "stop_sequence": None,
               "usage": {"input_tokens": 1, "output_tokens": 0}}
    if not body.get("stream"):
        return {**message, "content": [block], "stop_reason": stop}
    events = (
        ("message_start", {"message": message}),
        ("content_block_start", {"index": 0, "content_block": start}),
        ("content_block_delta", {"index": 0, "delta": delta}),
        ("content_block_stop", {"index": 0}),
        ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 1}}),
        ("message_stop", {}),
    )
    return "".join(f"event: {event}\ndata: " + json.dumps({"type": event, **data}) + "\n\n" for event, data in events)


@contextmanager
def stage_model(stage):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            path = self.path.partition("?")[0]
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if path == "/v1/messages/count_tokens":
                response = {"input_tokens": 1}
            elif path == "/v1/chat/completions":
                response = _openai(body, _reply(stage, body["messages"]))
            elif path == "/v1/messages":
                response = _anthropic(body, _reply(stage, body["messages"]))
            else:
                self.send_error(404)
                return
            payload = (response if isinstance(response, str) else json.dumps(response)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if isinstance(response, str) else "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


async def run_agent_stages(turn, context, workspace, mode, guarded, token, perform, retry_charge):
    async def invoke(stage, ref=None):
        def action():
            def execute():
                return perform(context, workspace, stage, guarded, token, ref)

            result = retry_charge(execute, context) if stage == "charge" else execute()
            return encode(stage, result)

        return decode(stage, await turn(stage, action))

    if mode == "recover":
        prepared = await invoke("prepare")
        return [prepared, await invoke("finalize", prepared.get("ref"))]
    return await invoke("prepare" if mode == "pause" else mode)
