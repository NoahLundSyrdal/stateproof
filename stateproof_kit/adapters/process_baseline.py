import json
import shutil
from pathlib import Path
from time import sleep

import httpx

from ..adapter import RuntimeAdapter
from ..spec import ScenarioOutcome, ScenarioRunContext
from ..verifier import SCENARIOS, capture_snapshot
from ._workflow import (
    audit, crash_worker, effect, grant, lost_receipt, observe, parallel_resume,
    run_worker, worker_command, worker_context, write_stage,
)


def worker() -> None:
    context, workspace, args = worker_context()
    mode, *rest = args
    steps = SCENARIOS[context.scenario_id].steps
    if mode in {"pause", "prepare", "replay"}:
        if mode != "replay":
            write_stage(context, workspace, 0)
        observe(context, steps[0])
    if mode == "pause":
        Path(rest[0]).touch()
        while True:
            sleep(1)
    if mode != "prepare":
        write_stage(context, workspace, 1)
        receipts = [effect(context)] if SCENARIOS[context.scenario_id].intents else []
        observe(context, steps[1])
        print(json.dumps({"steps": list(steps), "receipts": receipts}))
    else:
        print("{}")


class ProcessBaseline(RuntimeAdapter):
    name = "process-baseline"
    version = "0.1.0"

    def _initialize(self, context: ScenarioRunContext) -> Path:
        workspace = context.workdir / "workspace"
        workspace.mkdir()
        return workspace

    def _persist(self, context: ScenarioRunContext, workspace: Path) -> None:
        pass

    def _restore(self, context: ScenarioRunContext, workspace: Path) -> None:
        workspace.mkdir(exist_ok=True)

    def _command(self, context: ScenarioRunContext, workspace: Path, *args: str) -> list[str]:
        return worker_command(__name__, context, workspace, *args)

    def _crash(self, context: ScenarioRunContext, workspace: Path) -> None:
        ready = context.workdir / "ready"
        crash_worker(
            self._command(context, workspace, "pause", str(ready)), ready,
            lambda: self._persist(context, workspace),
        )

    def _recover(self, context: ScenarioRunContext, workspace: Path, mode: str = "replay") -> ScenarioOutcome:
        state = run_worker(self._command(context, workspace, mode))
        self._persist(context, workspace)
        return ScenarioOutcome(state["steps"], state["receipts"], workspace)

    def run_s1(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._initialize(context)
        self._crash(context, workspace)
        self._restore(context, workspace)
        return self._recover(context, workspace)

    def run_s2(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._initialize(context)
        try:
            effect(context)
        except httpx.ReadTimeout:
            lost_receipt(context)
        else:
            raise RuntimeError("first side effect did not time out")
        receipt = effect(context)
        self._persist(context, workspace)
        return ScenarioOutcome(reported_receipts=[receipt] if receipt else [], workspace_dir=workspace)

    def run_s3(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._initialize(context)
        token = grant(context)
        receipts = parallel_resume(lambda: effect(context, token=token))
        receipts.append(effect(context, token=token))
        self._persist(context, workspace)
        return ScenarioOutcome(reported_receipts=[receipt for receipt in receipts if receipt], workspace_dir=workspace)

    def run_s4(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._initialize(context)
        run_worker(self._command(context, workspace, "prepare"))
        self._persist(context, workspace)
        shutil.rmtree(workspace)
        self._restore(context, workspace)
        return self._recover(context, workspace, "finalize")

    def run_s5(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._initialize(context)
        self._crash(context, workspace)
        self._restore(context, workspace)
        snapshots = []
        for _ in range(3):
            outcome = self._recover(context, workspace)
            snapshots.append(capture_snapshot(workspace, audit(context)))
        outcome.recovery_snapshots = snapshots
        return outcome
