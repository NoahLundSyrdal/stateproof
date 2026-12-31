import json
import shutil
from contextlib import nullcontext
from pathlib import Path
from threading import Lock
from time import sleep

import httpx

from ..adapter import RuntimeAdapter
from ..durable_workspace import SnapshotWorkspace
from ..spec import ScenarioId, ScenarioOutcome, ScenarioRunContext
from ..verifier import SCENARIOS, capture_snapshot
from ._workflow import (
    audit, crash_worker, effect, grant, lost_receipt, observe, parallel_resume,
    run_worker, worker_command, worker_context, write_stage,
)

WORKER_TIMEOUT = 60


def effect_key(context):
    return f"{context.workdir.name}:{next(iter(SCENARIOS[context.scenario_id].intents))}"


def perform(context, workspace, stage, guarded, token=None, ref=None):
    spec = SCENARIOS[context.scenario_id]
    if stage == "charge":
        return {"receipt": effect(context, key=effect_key(context) if guarded else None)}
    if stage == "approve":
        return {"receipt": effect(context, token=token)}
    if stage == "pending":
        return {}
    store = SnapshotWorkspace(context.workdir / "snapshots")
    if stage == "prepare":
        write_stage(context, workspace, 0)
        result = {"step": spec.steps[0]}
        if guarded:
            result["ref"] = store.commit(workspace, "prepare")
    elif stage == "finalize":
        if guarded and context.scenario_id == ScenarioId.S4_SANDBOX_RESTART:
            if ref is None:
                raise RuntimeError("missing durable workspace reference")
            store.restore(workspace, ref)
        write_stage(context, workspace, 1)
        result = {"step": spec.steps[1]}
        if spec.intents:
            result["receipt"] = effect(context, key=effect_key(context) if guarded else None)
    else:
        raise ValueError(f"unknown stage {stage}")
    observe(context, result["step"])
    return result


def retry_charge(invoke, context):
    try:
        invoke()
    except httpx.ReadTimeout:
        lost_receipt(context)
        return invoke()
    raise RuntimeError("first side effect did not time out")


def worker_main(run_stages):
    context, workspace, (mode, guarded, backend_url, token) = worker_context()
    results = run_stages(context, workspace, mode, guarded == "1", backend_url, token or None)
    if mode == "pause":
        (context.workdir / "ready").touch()
        while True:
            sleep(1)
    print(json.dumps(results))


class StagedRuntime(RuntimeAdapter):
    guarded = False
    worker_module: str

    def backend(self):
        return nullcontext("")

    def _command(self, context, workspace, mode, url, token=""):
        return worker_command(self.worker_module, context, workspace, mode, str(int(self.guarded)), url, token)

    def _run(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = context.workdir / "workspace"
        workspace.mkdir()
        scenario = context.scenario_id
        with self.backend() as url:
            def run(mode, token=""):
                return run_worker(self._command(context, workspace, mode, url, token), timeout=WORKER_TIMEOUT)

            if scenario == ScenarioId.S2_SIDE_EFFECT_TIMEOUT:
                receipts = [run("charge")["receipt"]]
                return ScenarioOutcome(reported_receipts=receipts, workspace_dir=workspace)
            if scenario == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
                run("pending")
                token = grant(context)
                lock = Lock()
                completed = False

                def resume(approval=token):
                    nonlocal completed
                    if not self.guarded:
                        return run("approve", approval)["receipt"]
                    with lock:
                        if completed or not approval:
                            return None
                        receipt = run("approve", approval)["receipt"]
                        completed = receipt is not None
                        return receipt

                attempts = parallel_resume(resume)
                attempts.append(resume(""))
                receipts = [receipt for receipt in attempts if receipt]
                return ScenarioOutcome(reported_receipts=receipts, workspace_dir=workspace)
            if scenario == ScenarioId.S4_SANDBOX_RESTART:
                run("prepare")
                shutil.rmtree(workspace)
                workspace.mkdir()
            else:
                crash_worker(
                    self._command(context, workspace, "pause", url), context.workdir / "ready",
                    timeout=WORKER_TIMEOUT,
                )

            snapshots = []
            for _ in range(3 if scenario == ScenarioId.S5_RECOVERY_DETERMINISM else 1):
                results = run("recover")
                if scenario == ScenarioId.S5_RECOVERY_DETERMINISM:
                    snapshots.append(capture_snapshot(workspace, audit(context)))
            return ScenarioOutcome(
                [result["step"] for result in results],
                [result["receipt"] for result in results if result.get("receipt")],
                workspace, snapshots,
            )

    run_s1 = run_s2 = run_s3 = run_s4 = run_s5 = _run
