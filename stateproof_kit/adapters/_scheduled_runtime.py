import os
import shutil
import signal
import socket
import subprocess
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep

import httpx

from ..adapter import RuntimeAdapter
from ..spec import ScenarioId, ScenarioOutcome
from ..verifier import capture_snapshot
from ._staged_runtime import WORKER_TIMEOUT, perform
from ._workflow import audit, grant, lost_receipt, parallel_resume, worker_command, worker_context


def local_binary(variable, name):
    local = Path.home() / ".local" / "bin" / name
    return os.environ.get(variable) or shutil.which(name) or (str(local) if os.access(local, os.X_OK) else None)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(check, label, *, timeout=WORKER_TIMEOUT):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        result = check()
        if result:
            return result
        sleep(0.1)
    raise RuntimeError(f"timed out waiting for {label}")


@contextmanager
def process(command, root, label, **env):
    log = root / f"{label}.log"
    with log.open("w") as output, subprocess.Popen(
        command, cwd=root, env={**os.environ, **env}, stdout=output, stderr=subprocess.STDOUT,
    ) as child:
        try:
            yield child
        except Exception as exc:
            if child.poll() not in {None, 0, -signal.SIGKILL}:
                raise RuntimeError(f"{label} exited {child.returncode}: {log.read_text().strip()[-2000:]}") from exc
            raise
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)


def ready(child, url):
    def check():
        if child.poll() is not None:
            raise RuntimeError(f"process exited before {url} became ready")
        try:
            return httpx.get(url, timeout=1).is_success
        except httpx.TransportError:
            return False

    wait_for(check, url)


def serve(app_factory):
    import uvicorn

    context, workspace, (port, guarded, backend_url) = worker_context()
    sdk_app = app_factory(context, workspace, guarded == "1", backend_url)

    async def app(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/health":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})
        else:
            await sdk_app(scope, receive, send)

    uvicorn.run(app, host="127.0.0.1", port=int(port), log_level="warning", lifespan="off")


def action(context, workspace, guarded, stage, token=None, ref=None):
    try:
        return perform(context, workspace, stage, guarded, token, ref)
    except httpx.ReadTimeout:
        if stage == "charge":
            lost_receipt(context)
        raise


def hold(context):
    (context.workdir / "ready").touch()
    wait_for((context.workdir / "resume").exists, "resume signal")
    return True


def outcome(results, workspace, snapshots=None):
    return ScenarioOutcome(
        [r["step"] for r in results if "step" in r],
        [r["receipt"] for r in results if r.get("receipt")],
        workspace, snapshots or [],
    )


class ScheduledRuntime(RuntimeAdapter):
    guarded = False
    worker_module: str

    def _worker(self, context, workspace, port, backend_url, label):
        command = worker_command(
            self.worker_module, context, workspace, str(port), str(int(self.guarded)), backend_url,
        )
        return process(command, context.workdir, label)

    def approve(self, backend, context):
        backend.result(backend.submit("pending"))
        token = grant(context)
        attempts = parallel_resume(lambda: backend.submit("approve", token))
        return backend.approval_results(attempts + [backend.submit("approve")])

    def _run(self, context):
        workspace = context.workdir / "workspace"
        workspace.mkdir()
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        scenario = context.scenario_id
        with self.server(context) as backend, self._worker(
            context, workspace, port, backend.url, "worker",
        ) as child:
            ready(child, url + "/health")
            backend.register(url)
            if scenario == ScenarioId.S2_SIDE_EFFECT_TIMEOUT:
                results = backend.result(backend.submit("charge"))
                if len(audit(context)["attempts"]) != 2:
                    raise RuntimeError("runtime did not retry the post-commit timeout exactly once")
                return outcome(results, workspace)
            if scenario == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
                return outcome(self.approve(backend, context), workspace)

            handle = backend.submit("pipeline")
            wait_for((context.workdir / "ready").exists, "durably recorded prepare stage")
            if scenario == ScenarioId.S4_SANDBOX_RESTART:
                shutil.rmtree(workspace)
                workspace.mkdir()
                (context.workdir / "resume").touch()
                return outcome(backend.result(handle), workspace)

            child.kill()
            if child.wait(timeout=5) != -signal.SIGKILL:
                raise RuntimeError("worker was not terminated by SIGKILL")
            repeats = 3 if scenario == ScenarioId.S5_RECOVERY_DETERMINISM else 1
            results = None
            snapshots = []
            for index in range(repeats):
                with self._worker(context, workspace, port, backend.url, f"recovery-{index}") as recovery:
                    ready(recovery, url + "/health")
                    (context.workdir / "resume").touch()
                    recovered = backend.result(handle)
                    if results is not None and recovered != results:
                        raise RuntimeError("recovery returned a different result for the same execution")
                    results = recovered
                    if repeats > 1:
                        snapshots.append(capture_snapshot(workspace, audit(context)))
            return outcome(results, workspace, snapshots)

    run_s1 = run_s2 = run_s3 = run_s4 = run_s5 = _run
