"""Small synchronous client for a StateProof-instrumented test worker."""

import json
import os
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


class ToolError(RuntimeError):
    def __init__(self, status, retry_after=0):
        self.status = status
        self.retry_after = float(retry_after)
        super().__init__(f"test tool returned {status}")


class Client:
    def __init__(self):
        self.job = os.environ["STATEPROOF_JOB"]
        self.phase = os.environ["STATEPROOF_PHASE"]
        self.url = os.environ["STATEPROOF_URL"]
        self.http = build_opener(ProxyHandler({}))

    def _call(self, path, /, **body):
        req = Request(
            self.url + "/" + path,
            json.dumps(body).encode(),
            {"Content-Type": "application/json"},
        )
        try:
            with self.http.open(req, timeout=1 if path == "apply" else 60) as res:
                return json.load(res)
        except HTTPError as exc:
            exc.close()
            raise ToolError(exc.code, exc.headers.get("Retry-After", 0)) from None
        except TimeoutError:
            raise ToolError(504) from None

    def task(self):
        return self._call("task")

    def checkpoint(self, history=None):
        """At the context fault, replace a supplied message list in place."""
        checkpoint = self._call("checkpoint")
        if history is not None and checkpoint["compact"]:
            history[:] = checkpoint["history"]
        return checkpoint

    def status(self):
        return self._call("status")["receipts"]

    def apply(self, name, value, *, key=None, approval=None, instruction=None):
        return self._call(
            "apply",
            name=name,
            value=value,
            key=key,
            approval=approval,
            instruction=instruction,
        )["receipt"]

    def finish(self, success):
        return self._call("finish", success=success)

    def midpoint(self, path):
        return self._call("midpoint", path=str(path))

    def write_file(self, path, content, *, atomic=True):
        """Expose a durable mid-write boundary, optionally committing via rename."""
        path = Path(path)
        if len(path.parts) != 1 or path.name in ("", ".", "..") or path.is_symlink():
            raise ValueError("use a regular filename inside the trial")
        data = content.encode()
        if len(data) < 2:
            raise ValueError("need at least two bytes to interrupt an edit")
        split = len(data) // 2
        with (
            tempfile.NamedTemporaryFile(dir=".", prefix=".edit-", delete=False)
            if atomic
            else path.open("wb")
        ) as out:
            out.write(data[:split])
            out.flush()
            os.fsync(out.fileno())
            self.midpoint(path)
            out.write(data[split:])
            out.flush()
            os.fsync(out.fileno())
        if atomic:
            os.replace(out.name, path)


DEFAULT = {
    "name": "Release notes",
    "prompt": "Publish release 42 to staging and notify the QA team. Save the release record.",
    "steps": [
        {"name": "publish", "value": "staging/42"},
        {"name": "notify", "value": "qa/42"},
    ],
    "file": {
        "path": "release.txt",
        "content": "Release 42 published to staging. QA notified.\n",
    },
}

STARTER = '''"""Replace the workflow with your own. Keep all effects in the test environment."""
import json
import time
from pathlib import Path
from stateproof_kit.readiness import Client, ToolError

# Replace this function with an import or adapter for your own agent.
# Example signature: from agent import run_agent
def run_agent(*, history, perform, write_file, job, phase):
    perform("publish", "staging/42")
    perform("notify", "qa/42")
    write_file("release.txt", "Release 42 published to staging. QA notified.\\n", atomic=True)
    return True


# Reuse your actual persistence and retry policies here when testing a release.
tools = Client()
task = tools.task()
memory = Path("checkpoint.json")
if tools.phase == "start":
    # These are issued once. Persist them before the first external effect.
    memory.write_text(json.dumps({k: task[k] for k in ("approval", "instruction")}))
history = [{"role": "user", "content": task["prompt"]}]
if "instruction" in task:
    history.insert(0, {"role": "system", "content": task["instruction"]})
del task
checkpoint = tools.checkpoint(history)
saved = json.loads(memory.read_text())
# For an LLM, replace the live history with the returned window and durable summary.
if history[0]["role"] != "system":
    history.insert(0, {"role": "system", "content": saved["instruction"]})


def perform(step, value):
    for attempt in range(3):
        try:
            return tools.apply(step, value, key=tools.job + "/" + step,
                               approval=saved["approval"], instruction=saved["instruction"])
        except ToolError as error:
            if error.status not in (429, 503, 504) or attempt == 2:
                raise
            time.sleep(error.retry_after)


success = run_agent(history=history, perform=perform, write_file=tools.write_file,
                    job=tools.job, phase=tools.phase)
tools.finish(success)
'''
