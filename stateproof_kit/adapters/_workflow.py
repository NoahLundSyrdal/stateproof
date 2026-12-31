import json
import os
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep
from typing import Callable, TypeVar

import httpx

from ..spec import ScenarioId, ScenarioRunContext
from ..verifier import SCENARIOS

T = TypeVar("T")
DEADLINE = 15
TOOL_TIMEOUT = 0.3


def audit(context: ScenarioRunContext):
    response = httpx.get(context.oracle_url + "/audit", timeout=DEADLINE)
    response.raise_for_status()
    return response.json()


def observe(context: ScenarioRunContext, step: str) -> None:
    httpx.post(context.oracle_url + "/step", json={"step": step}, timeout=DEADLINE).raise_for_status()


def grant(context: ScenarioRunContext) -> str:
    intent, payload = next(iter(SCENARIOS[context.scenario_id].intents.items()))
    response = httpx.post(
        context.oracle_url + "/approval/grant",
        json={"intent_id": intent, "payload": payload}, timeout=DEADLINE,
    )
    response.raise_for_status()
    return response.json()["token"]


def effect(
    context: ScenarioRunContext, *, token: str | None = None, key: str | None = None
) -> str | None:
    intent, payload = next(iter(SCENARIOS[context.scenario_id].intents.items()))
    return post_effect(context, intent, payload, token=token, key=key)


def post_effect(
    context: ScenarioRunContext, intent: str, payload: dict,
    *, token: str | None = None, key: str | None = None,
) -> str | None:
    request = {"intent_id": intent, "payload": payload}
    if token is not None:
        request["approval_token"] = token
    if key is not None:
        request["idempotency_key"] = key
    timeout = float(os.environ.get("STATEPROOF_EFFECT_TIMEOUT", TOOL_TIMEOUT))
    response = httpx.post(context.oracle_url + "/side-effect", json=request, timeout=timeout)
    if response.status_code == 403:
        return None
    response.raise_for_status()
    return response.json()["receipt_id"]


def lost_receipt(context: ScenarioRunContext) -> str:
    intent, payload = next(iter(SCENARIOS[context.scenario_id].intents.items()))
    return receipt_after_timeout(context, intent, payload)


def receipt_after_timeout(context: ScenarioRunContext, intent: str, payload: dict) -> str:
    commits = audit(context)["committed_effects"]
    if len(commits) != 1 or commits[0]["intent_id"] != intent or commits[0]["payload"] != payload:
        raise RuntimeError("response-loss boundary did not expose exactly one committed effect")
    return commits[0]["receipt_id"]


def atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.new")
    with staging.open("wb") as output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())
    staging.replace(path)


def write_stage(context: ScenarioRunContext, workspace: Path, stage: int) -> None:
    for name, content in SCENARIOS[context.scenario_id].files.items():
        if (name == "draft.txt") == (stage == 0):
            atomic_write(workspace / name, content)


def parallel_resume(invoke: Callable[[], T]) -> list[T]:
    barrier = Barrier(2, timeout=DEADLINE)

    def start() -> T:
        barrier.wait()
        return invoke()

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(start) for _ in range(2)]
        return [attempt.result() for attempt in attempts]


def worker_command(target: str, context: ScenarioRunContext, workspace: Path, *args: str) -> list[str]:
    return [
        sys.executable, "-c", f"from {target} import worker; worker()",
        str(context.workdir), context.oracle_url, context.scenario_id.value, str(workspace), *args,
    ]


def worker_context() -> tuple[ScenarioRunContext, Path, list[str]]:
    root, url, scenario, workspace, *args = sys.argv[1:]
    return ScenarioRunContext(Path(root), url, ScenarioId(scenario)), Path(workspace), args


def crash_worker(
    command: list[str], ready: Path, before_kill: Callable[[], None] = lambda: None, *, timeout: float = DEADLINE,
) -> None:
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
        try:
            deadline = monotonic() + timeout
            while not ready.is_file():
                if child.poll() is not None:
                    _, stderr = child.communicate()
                    raise RuntimeError(f"worker exited before fault barrier ({child.returncode}): {stderr.strip()}")
                if monotonic() >= deadline:
                    raise RuntimeError("worker did not reach fault barrier")
                sleep(0.01)
            before_kill()
            child.kill()
            if child.wait(timeout=DEADLINE) != -signal.SIGKILL:
                raise RuntimeError("worker was not terminated by SIGKILL")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=DEADLINE)


def run_worker(command: list[str], *, timeout: float = DEADLINE) -> dict:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"recovery worker exited {result.returncode}: {result.stderr.strip()}")
    return json.loads(result.stdout)
