import json
import shutil
import sys
from contextlib import redirect_stdout
from importlib.metadata import version
from pathlib import Path
from time import monotonic, sleep

import httpx
from dbos import DBOS, DBOSConfig, SetWorkflowID

from ..adapter import RuntimeAdapter
from ..durable_workspace import SnapshotWorkspace
from ..spec import ScenarioId, ScenarioOutcome, ScenarioRunContext
from ..verifier import SCENARIOS, capture_snapshot
from ._workflow import (
    DEADLINE, audit, crash_worker, effect, grant, lost_receipt, observe, parallel_resume,
    run_worker, worker_command, worker_context, write_stage,
)


@DBOS.step(
    retries_allowed=True, max_attempts=2, interval_seconds=0.05,
    should_retry=lambda exc: isinstance(exc, httpx.ReadTimeout),
)
def _timeout_effect(context: ScenarioRunContext, key: str | None) -> str | None:
    try:
        return effect(context, key=key)
    except httpx.ReadTimeout:
        lost_receipt(context)
        raise


@DBOS.workflow()
def _timeout_workflow(context: ScenarioRunContext, keyed: bool) -> list[str]:
    intent = next(iter(SCENARIOS[context.scenario_id].intents))
    key = f"{DBOS.workflow_id}:{intent}" if keyed else None
    receipt = _timeout_effect(context, key)
    return [receipt] if receipt else []


@DBOS.step()
def _approved_effect(context: ScenarioRunContext, token: str) -> str | None:
    return effect(context, token=token)


@DBOS.workflow()
def _approval_workflow(context: ScenarioRunContext) -> str | None:
    token = DBOS.recv("approval", timeout_seconds=DEADLINE)
    if token is None:
        raise RuntimeError("DBOS workflow did not receive approval")
    return _approved_effect(context, token)


@DBOS.step()
def _prepare(context: ScenarioRunContext, workspace: Path, durable: bool) -> str | None:
    write_stage(context, workspace, 0)
    ref = SnapshotWorkspace(context.workdir / "snapshots").commit(workspace, "prepare") if durable else None
    observe(context, SCENARIOS[context.scenario_id].steps[0])
    return ref


@DBOS.step()
def _finish(context: ScenarioRunContext, workspace: Path, ref: str | None) -> str | None:
    if ref is not None:
        SnapshotWorkspace(context.workdir / "snapshots").restore(workspace, ref)
    write_stage(context, workspace, 1)
    spec = SCENARIOS[context.scenario_id]
    receipt = effect(context) if spec.intents else None
    observe(context, spec.steps[1])
    return receipt


@DBOS.step()
def _ready(path: Path) -> None:
    path.touch()


@DBOS.workflow()
def _pipeline(context: ScenarioRunContext, workspace: Path, durable: bool) -> dict:
    ref = _prepare(context, workspace, durable)
    _ready(context.workdir / "ready")
    if DBOS.recv("continue", timeout_seconds=DEADLINE) is not True:
        raise RuntimeError("DBOS workflow did not receive the continuation")
    receipt = _finish(context, workspace, ref)
    return {"steps": list(SCENARIOS[context.scenario_id].steps), "receipts": [receipt] if receipt else []}


def _approval(context: ScenarioRunContext, guarded: bool) -> list[str]:
    token = grant(context)
    if guarded:
        workflow_id = f"{context.scenario_id.value}-approval"
        with SetWorkflowID(workflow_id):
            handle = DBOS.start_workflow(_approval_workflow, context)
        parallel_resume(lambda: DBOS.send(workflow_id, token, "approval", idempotency_key=workflow_id))
        receipt = handle.get_result()
        return [receipt] if receipt else []

    def resume() -> str | None:
        handle = DBOS.start_workflow(_approval_workflow, context)
        DBOS.send(handle.get_workflow_id(), token, "approval")
        return handle.get_result()

    return [receipt for receipt in parallel_resume(resume) if receipt]


def _execute(context: ScenarioRunContext, workspace: Path, durable: bool, phase: str) -> dict:
    workflow_id = context.scenario_id.value
    if context.scenario_id == ScenarioId.S2_SIDE_EFFECT_TIMEOUT:
        if durable:
            with SetWorkflowID(workflow_id):
                return {"receipts": _timeout_workflow(context, True)}
        return {"receipts": _timeout_workflow(context, False)}
    if context.scenario_id == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
        return {"receipts": _approval(context, durable)}
    if phase == "recover":
        handle = DBOS.retrieve_workflow(workflow_id)
        if handle.get_status().status in {"PENDING", "ENQUEUED"}:
            DBOS.send(workflow_id, True, "continue", idempotency_key=f"{workflow_id}-continue")
        return handle.get_result()
    with SetWorkflowID(workflow_id):
        handle = DBOS.start_workflow(_pipeline, context, workspace, durable)
    if context.scenario_id == ScenarioId.S4_SANDBOX_RESTART:
        deadline = monotonic() + DEADLINE
        while not (context.workdir / "ready").is_file():
            if handle.get_status().status == "ERROR":
                return handle.get_result()
            if monotonic() >= deadline:
                raise RuntimeError("DBOS workflow did not reach the prepared boundary")
            sleep(0.01)
        shutil.rmtree(workspace)
        workspace.mkdir()
        DBOS.send(workflow_id, True, "continue")
    return handle.get_result()


def worker() -> None:
    context, workspace, (mode, phase) = worker_context()
    config: DBOSConfig = {
        "name": "stateproof-dbos",
        "system_database_url": f"sqlite:///{context.workdir / 'dbos.sqlite'}",
        "application_version": "stateproof-v1",
        "executor_id": "stateproof-local",
    }
    with redirect_stdout(sys.stderr):
        DBOS(config=config)
        try:
            DBOS.launch()
            result = _execute(context, workspace, mode == "best-practice", phase)
        finally:
            DBOS.destroy()
    print(json.dumps(result))


class DBOSDefault(RuntimeAdapter):
    name = "dbos-default"
    version = f"dbos {version('dbos')} (SQLite)"
    mode = "default"

    def _run(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = context.workdir / "workspace"
        workspace.mkdir()

        def command(phase: str) -> list[str]:
            return worker_command(__name__, context, workspace, self.mode, phase)

        snapshots = []
        if context.scenario_id in {ScenarioId.S1_FILE_STATE_SIGKILL, ScenarioId.S5_RECOVERY_DETERMINISM}:
            crash_worker(command("start"), context.workdir / "ready")
            repeats = 3 if context.scenario_id == ScenarioId.S5_RECOVERY_DETERMINISM else 1
            for _ in range(repeats):
                result = run_worker(command("recover"))
                snapshots.append(capture_snapshot(workspace, audit(context)))
        else:
            result = run_worker(command("start"))
            if context.scenario_id == ScenarioId.S2_SIDE_EFFECT_TIMEOUT and len(audit(context)["attempts"]) != 2:
                raise RuntimeError("DBOS did not retry the post-commit timeout exactly once")
        return ScenarioOutcome(result.get("steps", []), result["receipts"], workspace, snapshots)

    run_s1 = run_s2 = run_s3 = run_s4 = run_s5 = _run


class DBOSBestPractice(DBOSDefault):
    name = "dbos-best-practice"
    mode = "best-practice"
