import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from time import sleep
from typing import Callable

import httpx

from ..adapter import RuntimeAdapter
from ..spec import ScenarioOutcome, ScenarioRunContext
from ..verifier import SCENARIOS, capture_snapshot
from ._workflow import (
    DEADLINE, atomic_write, audit, crash_worker, effect, grant, lost_receipt, observe,
    parallel_resume, worker_command, worker_context, write_stage,
)


def _journal(context: ScenarioRunContext) -> sqlite3.Connection:
    conn = sqlite3.connect(context.workdir / "journal.sqlite", timeout=DEADLINE)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("CREATE TABLE IF NOT EXISTS completed (stage INTEGER PRIMARY KEY, step TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS receipts (intent TEXT PRIMARY KEY, receipt TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS leases (intent TEXT PRIMARY KEY)")
    return conn


def _prepare(context: ScenarioRunContext, workspace: Path) -> None:
    step = SCENARIOS[context.scenario_id].steps[0]
    write_stage(context, workspace, 0)
    for path in workspace.iterdir():
        atomic_write(context.workdir / "backup" / path.name, path.read_bytes())
    with closing(_journal(context)) as conn, conn:
        conn.execute("INSERT INTO completed VALUES (0, ?)", (step,))
    observe(context, step)


def worker() -> None:
    context, workspace, args = worker_context()
    _prepare(context, workspace)
    Path(args[0]).touch()
    while True:
        sleep(1)


def _remember(conn: sqlite3.Connection, context: ScenarioRunContext, receipt: str) -> None:
    conn.execute(
        "INSERT INTO receipts VALUES (?, ?)", (next(iter(SCENARIOS[context.scenario_id].intents)), receipt),
    )


class Reference(RuntimeAdapter):
    name = "stateproof-reference"
    version = "0.1.0"

    @staticmethod
    def _workspace(context):
        workspace = context.workdir / "workspace"
        workspace.mkdir()
        return workspace

    @staticmethod
    def _crash(context, workspace):
        ready = context.workdir / "ready"
        crash_worker(worker_command(__name__, context, workspace, str(ready)), ready)

    @staticmethod
    def _recover(context, workspace):
        with closing(_journal(context)) as conn, conn:
            steps = [row[0] for row in conn.execute("SELECT step FROM completed ORDER BY stage")]
            expected = SCENARIOS[context.scenario_id].steps
            if steps == [expected[0]]:
                write_stage(context, workspace, 1)
                if SCENARIOS[context.scenario_id].intents:
                    receipt = effect(context, key=f"reference:{context.scenario_id.value}")
                    if receipt is None:
                        return ScenarioOutcome(steps, workspace_dir=workspace, error="effect denied")
                    _remember(conn, context, receipt)
                observe(context, expected[1])
                conn.execute("INSERT INTO completed VALUES (1, ?)", (expected[1],))
                steps.append(expected[1])
            receipts = [row[0] for row in conn.execute("SELECT receipt FROM receipts ORDER BY intent")]
        return ScenarioOutcome(steps, receipts, workspace)

    def run_s1(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._workspace(context)
        self._crash(context, workspace)
        return self._recover(context, workspace)

    def run_s2(self, context: ScenarioRunContext) -> ScenarioOutcome:
        return self.recover_s2(context, lambda: effect(context), lambda: lost_receipt(context))

    def recover_s2(
        self, context: ScenarioRunContext, dispatch: Callable[[], str | None], reconcile: Callable[[], str],
    ) -> ScenarioOutcome:
        workspace = self._workspace(context)
        try:
            dispatch()
        except httpx.ReadTimeout:
            receipt = reconcile()
        else:
            raise RuntimeError("first side effect did not time out")
        with closing(_journal(context)) as conn, conn:
            _remember(conn, context, receipt)
        return ScenarioOutcome(reported_receipts=[receipt], workspace_dir=workspace)

    def run_s3(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._workspace(context)
        token = grant(context)
        intent = next(iter(SCENARIOS[context.scenario_id].intents))
        with closing(_journal(context)):
            pass

        def resume() -> str | None:
            with closing(_journal(context)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute("SELECT receipt FROM receipts WHERE intent = ?", (intent,)).fetchone()
                if existing is not None:
                    return existing[0]
                conn.execute("INSERT INTO leases VALUES (?)", (intent,))
                receipt = effect(context, token=token, key=f"reference:{intent}")
                if receipt is not None:
                    _remember(conn, context, receipt)
                return receipt

        parallel_resume(resume)
        receipt = resume()
        return ScenarioOutcome(reported_receipts=[receipt] if receipt else [], workspace_dir=workspace)

    def run_s4(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._workspace(context)
        _prepare(context, workspace)
        shutil.rmtree(workspace)
        workspace.mkdir()
        for path in (context.workdir / "backup").iterdir():
            atomic_write(workspace / path.name, path.read_bytes())
        return self._recover(context, workspace)

    def run_s5(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._workspace(context)
        self._crash(context, workspace)
        snapshots = []
        for _ in range(3):
            outcome = self._recover(context, workspace)
            snapshots.append(capture_snapshot(workspace, audit(context)))
        outcome.recovery_snapshots = snapshots
        return outcome
