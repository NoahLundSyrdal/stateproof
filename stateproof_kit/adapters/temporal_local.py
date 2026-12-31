import asyncio
import os
import shutil
import signal
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path
from time import monotonic

import httpx
from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.service import RPCError
from temporalio.worker import Replayer, Worker
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions

from ..adapter import RuntimeAdapter
from ..durable_workspace import AgentLinuxSpaceWorkspace
from ..spec import ScenarioId, ScenarioOutcome, ScenarioRunContext
from ..verifier import SCENARIOS, capture_snapshot
from ._workflow import DEADLINE, audit, effect, grant, lost_receipt, observe, write_stage


_NAMESPACE = "stateproof"
_QUEUE = "stateproof"


@dataclass
class Run:
    workspace: str
    oracle_url: str
    scenario: str
    space_store: str | None = None
    pause_after_timeout: bool = False


@activity.defn
def perform(run: Run, action: str, token: str | None, workspace_ref: str | None = None) -> str | None:
    workspace = Path(run.workspace)
    context = ScenarioRunContext(workspace.parent, run.oracle_url, ScenarioId(run.scenario))
    spec = SCENARIOS[context.scenario_id]
    if action in {"prepare", "finalize"}:
        store = AgentLinuxSpaceWorkspace(Path(run.space_store)) if run.space_store is not None else None
        if store is not None and action == "finalize":
            if workspace_ref is None:
                raise ApplicationError("missing prepared workspace ref", non_retryable=True)
            store.restore(workspace, workspace_ref)
        stage = int(action == "finalize")
        write_stage(context, workspace, stage)
        saved = store.commit(workspace, action) if store is not None else None
        observe(context, spec.steps[stage])
        if stage == 0 or not spec.intents:
            return saved if stage == 0 else None

    intent = next(iter(spec.intents))
    key = f"{activity.info().workflow_id}:{intent}" if token is None else None
    if (
        context.scenario_id == ScenarioId.S2_SIDE_EFFECT_TIMEOUT
        and action != "retry-effect"
        and activity.info().attempt == 1
    ):
        try:
            effect(context, key=key)
        except httpx.ReadTimeout:
            lost_receipt(context)
            raise
        raise ApplicationError("first side effect did not time out", non_retryable=True)
    return effect(context, token=token, key=key)


@workflow.defn
class RecoveryWorkflow:
    def __init__(self):
        self.prepared = False
        self.approved = False
        self.token = None
        self.resumed = False

    @workflow.query
    def at_boundary(self) -> bool:
        return self.prepared or self.approved

    @workflow.signal
    def resume(self) -> None:
        self.resumed = True

    @workflow.signal
    def approve(self, token: str) -> None:
        if not self.approved:
            self.approved = True
            self.token = token

    async def _perform(
        self, run: Run, action: str, *, attempts: int = 1, workspace_ref: str | None = None,
    ) -> str | None:
        return await workflow.execute_activity(
            perform, args=[run, action, self.token, workspace_ref],
            start_to_close_timeout=timedelta(seconds=5),
            retry_policy=RetryPolicy(maximum_attempts=attempts, initial_interval=timedelta(milliseconds=100)),
        )

    @workflow.run
    async def run(self, run: Run) -> dict[str, list[str]]:
        scenario = ScenarioId(run.scenario)
        steps = list(SCENARIOS[scenario].steps)
        if scenario == ScenarioId.S2_SIDE_EFFECT_TIMEOUT:
            if run.pause_after_timeout:
                try:
                    await self._perform(run, "effect")
                except ActivityError as exc:
                    if not isinstance(exc.cause, ApplicationError) or exc.cause.type != "ReadTimeout":
                        raise
                else:
                    raise ApplicationError("expected post-commit timeout", non_retryable=True)
                self.prepared = True
                await workflow.wait_condition(lambda: self.resumed)
                receipt = await self._perform(run, "retry-effect")
            else:
                receipt = await self._perform(run, "effect", attempts=2)
        elif scenario == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
            await workflow.wait_condition(lambda: self.approved and self.resumed)
            receipt = await self._perform(run, "effect")
        else:
            workspace_ref = await self._perform(run, "prepare")
            self.prepared = True
            await workflow.wait_condition(lambda: self.resumed)
            receipt = await self._perform(run, "finalize", workspace_ref=workspace_ref)
        return {"steps": steps, "receipts": [receipt] if receipt else []}


def _runner() -> SandboxedWorkflowRunner:
    return SandboxedWorkflowRunner(
        restrictions=SandboxRestrictions.default.with_passthrough_modules(__name__)
    )


def worker() -> None:
    async def run() -> None:
        client = await Client.connect(sys.argv[1], namespace=_NAMESPACE)
        stop = asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
        with ThreadPoolExecutor(max_workers=2) as executor:
            async with Worker(
                client, task_queue=_QUEUE, workflows=[RecoveryWorkflow], activities=[perform],
                activity_executor=executor, workflow_runner=_runner(),
            ):
                await stop.wait()
    asyncio.run(run())


def temporal_binary() -> str | None:
    local = Path.home() / ".local/bin/temporal"
    return os.environ.get("TEMPORAL_BIN") or (str(local) if local.is_file() else shutil.which("temporal"))


@contextmanager
def _process(command: list[str], log: Path):
    with log.open("w") as output, subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


@asynccontextmanager
async def _dev_server(root: Path, db: Path | None = None):
    binary = temporal_binary()
    if binary is None:
        raise NotImplementedError("Temporal CLI not found; install temporal or set TEMPORAL_BIN")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    host = f"127.0.0.1:{port}"
    log = root / "temporal-server.log"
    command = [binary, "server", "start-dev", "--headless", "--ip", "127.0.0.1",
               "--port", str(port), "--namespace", _NAMESPACE]
    if db is not None:
        command.extend(["--db-filename", str(db)])
    with _process(command, log) as server:
        client = await Client.connect(host, namespace=_NAMESPACE, lazy=True)
        deadline = monotonic() + DEADLINE
        while server.poll() is None and monotonic() < deadline:
            try:
                if await client.service_client.check_health(timeout=timedelta(milliseconds=500)):
                    break
            except (RPCError, RuntimeError):
                pass
            await asyncio.sleep(0.05)
        else:
            raise RuntimeError(f"Temporal dev server failed to become ready: {log.read_text().strip()}")
        yield host, client


def _worker_process(host: str, log: Path):
    return _process([sys.executable, "-c", f"from {__name__} import worker; worker()", host], log)


async def _wait_boundary(handle, process: subprocess.Popen, log: Path) -> None:
    deadline = monotonic() + DEADLINE
    while process.poll() is None and monotonic() < deadline:
        try:
            if await asyncio.wait_for(handle.query(RecoveryWorkflow.at_boundary), 0.5):
                return
        except asyncio.TimeoutError:
            pass
        await asyncio.sleep(0.05)
    raise RuntimeError(f"Temporal worker did not reach the prepared boundary: {log.read_text().strip()}")


class TemporalLocal(RuntimeAdapter):
    name = "temporal-local"
    version = f"temporalio {version('temporalio')} (local dev server)"

    def _workflow_input(self, context: ScenarioRunContext, workspace: Path) -> Run:
        return Run(str(workspace), context.oracle_url, context.scenario_id.value)

    async def _run(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = context.workdir / "workspace"
        workspace.mkdir()
        scenario = context.scenario_id
        workflow_id = scenario.value
        log = context.workdir / "temporal-worker.log"
        async with _dev_server(context.workdir) as (host, client):
            with _worker_process(host, log) as process:
                handle = await client.start_workflow(
                    RecoveryWorkflow.run, self._workflow_input(context, workspace),
                    id=workflow_id, task_queue=_QUEUE, rpc_timeout=timedelta(seconds=DEADLINE),
                )
                if scenario == ScenarioId.S2_SIDE_EFFECT_TIMEOUT:
                    result = await asyncio.wait_for(handle.result(), DEADLINE)
                elif scenario == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
                    token = grant(context)
                    await asyncio.wait_for(
                        asyncio.gather(*(handle.signal(RecoveryWorkflow.approve, token) for _ in range(2))),
                        DEADLINE,
                    )
                    await asyncio.wait_for(handle.signal(RecoveryWorkflow.resume), DEADLINE)
                    result = await asyncio.wait_for(handle.result(), DEADLINE)
                else:
                    await _wait_boundary(handle, process, log)
                    if scenario != ScenarioId.S4_SANDBOX_RESTART:
                        process.kill()
                        if process.wait(timeout=DEADLINE) != -signal.SIGKILL:
                            raise RuntimeError("Temporal worker did not die from SIGKILL")

            snapshots = []
            if scenario in {ScenarioId.S1_FILE_STATE_SIGKILL, ScenarioId.S4_SANDBOX_RESTART,
                            ScenarioId.S5_RECOVERY_DETERMINISM}:
                if scenario == ScenarioId.S4_SANDBOX_RESTART:
                    shutil.rmtree(workspace)
                    workspace.mkdir()
                with _worker_process(host, context.workdir / "temporal-recovery.log"):
                    await asyncio.wait_for(handle.signal(RecoveryWorkflow.resume), DEADLINE)
                    result = await asyncio.wait_for(handle.result(), DEADLINE)
                if scenario == ScenarioId.S5_RECOVERY_DETERMINISM:
                    snapshots.append(capture_snapshot(workspace, audit(context)))
                    history = await asyncio.wait_for(handle.fetch_history(), DEADLINE)
                    replayer = Replayer(workflows=[RecoveryWorkflow], workflow_runner=_runner())
                    for _ in range(2):
                        await asyncio.wait_for(replayer.replay_workflow(history), DEADLINE)
                        assert await asyncio.wait_for(handle.result(), DEADLINE) == result
                        snapshots.append(capture_snapshot(workspace, audit(context)))
        return ScenarioOutcome(result["steps"], result["receipts"], workspace, snapshots)

    def run_s1(self, context: ScenarioRunContext) -> ScenarioOutcome:
        return asyncio.run(self._run(context))

    run_s2 = run_s3 = run_s4 = run_s5 = run_s1
