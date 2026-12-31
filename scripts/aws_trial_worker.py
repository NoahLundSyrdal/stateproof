"""EC2-side prepare/recover phases. The verifier and its oracle never run here."""

import argparse
import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from time import sleep

import httpx
from temporalio.worker import Replayer

from stateproof_kit.adapters._scheduled_runtime import wait_for
from stateproof_kit.adapters._workflow import audit, effect, lost_receipt, parallel_resume
from stateproof_kit.adapters.agent_linux import AgentLinux
from stateproof_kit.adapters.temporal_local import (
    _QUEUE, RecoveryWorkflow, _dev_server, _runner, _wait_boundary, _worker_process,
)
from stateproof_kit.adapters.temporal_space import TemporalSpace
from stateproof_kit.spec import ScenarioId, ScenarioOutcome, ScenarioRunContext
from stateproof_kit.verifier import capture_snapshot


def kill_verified(worker):
    worker.kill()
    if worker.wait(timeout=10) != -signal.SIGKILL:
        raise RuntimeError("worker did not terminate with SIGKILL")
    print("SIGKILL_VERIFIED", flush=True)


def boundary(context, worker):
    os.sync()
    (context.workdir / "boundary").touch()
    while worker.poll() is None and not (context.workdir / "kill").exists():
        sleep(0.1)
    if worker.poll() is not None:
        raise RuntimeError("worker exited before fault")
    kill_verified(worker)


async def temporal(context, workspace, phase, token):
    scenario = context.scenario_id
    root = context.workdir
    log = root / f"temporal-{phase}.log"
    async with _dev_server(root, root / "temporal.sqlite") as (host, client):
        with _worker_process(host, log) as worker:
            if phase == "prepare":
                workspace.mkdir()
                arg = TemporalSpace()._workflow_input(context, workspace)
                handle = await client.start_workflow(
                    RecoveryWorkflow.run, replace(arg, pause_after_timeout=True),
                    id=scenario.value, task_queue=_QUEUE,
                )
                if scenario == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
                    await asyncio.gather(*(handle.signal(RecoveryWorkflow.approve, token) for _ in range(2)))
                await _wait_boundary(handle, worker, log)
                await asyncio.to_thread(boundary, context, worker)
                return None

            handle = client.get_workflow_handle(scenario.value)
            if scenario == ScenarioId.S4_SANDBOX_RESTART:
                shutil.rmtree(workspace)
                workspace.mkdir()
            await handle.signal(RecoveryWorkflow.resume)
            result = await asyncio.wait_for(handle.result(), timeout=45)
            snapshots = []
            if scenario == ScenarioId.S5_RECOVERY_DETERMINISM:
                snapshots.append(capture_snapshot(workspace, audit(context)))
                history = await handle.fetch_history()
                replayer = Replayer(workflows=[RecoveryWorkflow], workflow_runner=_runner())
                for _ in range(2):
                    await replayer.replay_workflow(history)
                    snapshots.append(capture_snapshot(workspace, audit(context)))
            return ScenarioOutcome(result["steps"], result["receipts"], workspace, snapshots)


def effect_worker(context):
    if context.scenario_id == ScenarioId.S2_SIDE_EFFECT_TIMEOUT:
        try:
            effect(context)
        except httpx.ReadTimeout:
            lost_receipt(context)
        else:
            raise RuntimeError("expected post-commit timeout")
    (context.workdir / "prepared").touch()
    while True:
        sleep(1)


def agent_linux(context, workspace, phase, token):
    adapter = AgentLinux()
    scenario = context.scenario_id
    files = scenario in {
        ScenarioId.S1_FILE_STATE_SIGKILL, ScenarioId.S4_SANDBOX_RESTART, ScenarioId.S5_RECOVERY_DETERMINISM,
    }
    if phase == "prepare":
        adapter._initialize(context)
        prepared = context.workdir / "prepared"
        command = adapter._command(context, workspace, "pause", str(prepared)) if files else [
            sys.executable, "-m", "scripts.aws_trial_worker", "agent-linux", scenario.value,
            "effect-worker", str(context.workdir), context.oracle_url,
        ]
        with (context.workdir / "agent-worker.log").open("w") as log, subprocess.Popen(
            command, stdout=log, stderr=subprocess.STDOUT,
        ) as worker:
            try:
                def prepared_or_failed():
                    if worker.poll() is not None:
                        raise RuntimeError("Agent Linux fixture worker exited before prepare")
                    return prepared.exists()

                wait_for(prepared_or_failed, "Agent Linux prepared worker")
                adapter._persist(context, workspace)
                boundary(context, worker)
            finally:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait()
        return None
    if scenario == ScenarioId.S2_SIDE_EFFECT_TIMEOUT:
        return ScenarioOutcome(reported_receipts=[effect(context)], workspace_dir=workspace)
    if scenario == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
        receipts = parallel_resume(lambda: effect(context, token=token))
        receipts.append(effect(context, token=token))
        return ScenarioOutcome(reported_receipts=[receipt for receipt in receipts if receipt], workspace_dir=workspace)
    adapter._restore(context, workspace)
    if scenario != ScenarioId.S5_RECOVERY_DETERMINISM:
        return adapter._recover(context, workspace, "finalize")
    snapshots = []
    for _ in range(3):
        outcome = adapter._recover(context, workspace)
        snapshots.append(capture_snapshot(workspace, audit(context)))
    outcome.recovery_snapshots = snapshots
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("adapter", choices=["temporal-space", "agent-linux"])
    parser.add_argument("scenario", type=ScenarioId)
    parser.add_argument("phase", choices=["prepare", "recover", "effect-worker"])
    parser.add_argument("root", type=Path)
    parser.add_argument("oracle_url")
    parser.add_argument("--token")
    args = parser.parse_args()
    context = ScenarioRunContext(args.root.resolve(), args.oracle_url, args.scenario)
    if args.phase == "effect-worker":
        effect_worker(context)
        return
    context.workdir.mkdir(parents=True, exist_ok=True)
    workspace = context.workdir / "workspace"
    if args.adapter == "temporal-space":
        outcome = asyncio.run(temporal(context, workspace, args.phase, args.token))
    else:
        outcome = agent_linux(context, workspace, args.phase, args.token)
    if outcome is not None:
        print(json.dumps({
            "steps": outcome.reported_steps, "receipts": outcome.reported_receipts,
            "snapshots": outcome.recovery_snapshots,
        }))


if __name__ == "__main__":
    main()
