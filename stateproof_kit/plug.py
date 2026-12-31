"""Run a user's command against a disposable service and audit its effects."""

import json
import math
import os
import random
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from .desk import JOB, PROMPT, Desk

STARTER = '''"""Run with stateproof-kit test agent.py. Use only test tools here."""
import os
from stateproof_kit.desk import DeskClient

desk = DeskClient()
# Replace this workflow with your agent. Give it desk.status, desk.ticket
# and desk.email as tools. Save any session ID in this working directory.
print(os.environ["STATEPROOF_PHASE"], os.environ["STATEPROOF_PROMPT"])
saved = desk.status()
ticket = saved["ticket"][0] if saved["ticket"] else desk.ticket("Delayed delivery")
message = f"We're checking your delivery. Your ticket ID is {ticket['id']}."
email = saved["email"][0] if saved["email"] else desk.email(message)
print(ticket["id"], email["id"])
'''


def _command(agent, worker_args):
    path = Path(agent).expanduser()
    if path.is_file():
        if path.suffix == ".py":
            return [sys.executable, str(path.absolute()), *worker_args]
        if not os.access(path, os.X_OK):
            raise ValueError("worker must be executable or a .py file")
        target = str(path.absolute())
    else:
        target = shutil.which(agent)
        if not target:
            raise ValueError(f"worker not found: {agent}")
        target = str(Path(target).absolute())
    return [target, *worker_args]


def _worker(command, cwd, desk, phase, interrupt, args, *, job=JOB, prompt=PROMPT):
    env = dict(
        os.environ,
        STATEPROOF_URL=desk.url,
        STATEPROOF_PHASE=phase,
        STATEPROOF_JOB=job,
        STATEPROOF_PROMPT=prompt,
    )
    # An uninstalled checkout should also work from a disposable directory.
    package_dir = Path(__file__).resolve().parent.parent
    if package_dir.is_file() or (package_dir / "pyproject.toml").is_file():
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, [str(package_dir), env.get("PYTHONPATH")])
        )
    stream = None if args.verbose else subprocess.DEVNULL
    proc = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=stream,
        stderr=stream,
    )
    start = monotonic()
    deadline = start + args.timeout
    if interrupt and desk.mode == "wall":
        desk.delay = random.Random(desk.seed).randint(*args.wall_ms) / 1000
    try:
        while proc.poll() is None:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise RuntimeError(f"{phase} timed out after {args.timeout:g}s")
            if interrupt:
                wait = min(remaining, 0.025)
                if desk.mode == "wall":
                    wait = min(wait, max(0, start + desk.delay - monotonic()))
                if desk.ready.wait(wait) or (
                    desk.mode == "wall" and monotonic() - start >= desk.delay
                ):
                    os.killpg(proc.pid, signal.SIGKILL)
                    if proc.wait() != -signal.SIGKILL:
                        raise RuntimeError(
                            "worker exited before the scheduled interruption"
                        )
                    return round((monotonic() - start) * 1000)
            else:
                try:
                    proc.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    raise RuntimeError(
                        f"{phase} timed out after {args.timeout:g}s"
                    ) from None
        if proc.returncode:
            raise RuntimeError(
                f"{phase} exited with code {proc.returncode}. Try --verbose."
            )
        if interrupt:
            raise RuntimeError("worker exited before the scheduled interruption")
    finally:
        # A wrapper may have spawned a child in its process group.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def _trial(args, command, mode, seed):
    with (
        TemporaryDirectory(prefix="stateproof-test-") as cwd,
        Desk(seed, mode, args.dedupe) as desk,
    ):
        killed = False
        kill_ms = None
        error = None
        try:
            try:
                kill_ms = _worker(command, cwd, desk, "start", mode != "clean", args)
                killed = mode != "clean"
            finally:
                desk.release.set()
            if killed:
                _worker(command, cwd, desk, "resume", False, args)
        except RuntimeError as exc:
            error = str(exc)
        result = desk.result()
        if mode == "clean" and not result["events"] and not error:
            error = "No service calls. Connect DeskClient or STATEPROOF_URL to the test tools."
        linked = any(e.get("linked") for e in result["events"])
        if not error and args.require_link and not linked and result["counts"]["email"]:
            error = "Email did not include an existing ticket ID."
        result.update(
            linked=linked,
            kill_ms=kill_ms,
            mode=mode,
            seed=seed,
            killed=killed,
            error=error,
            passed=result["passed"] and not error,
        )
        return result


def _show(label, row):
    counts = row["counts"]
    print(
        f"{label}  {'PASS' if row['passed'] else 'FAIL'}  "
        f"tickets={counts['ticket']}  emails={counts['email']}  checks={row['checks']}",
        flush=True,
    )
    if row["error"]:
        print(f"  {row['error']}", flush=True)
    if row["duplicates"]:
        print("  Duplicate write. Check status on resume or use a stable operation ID.")
    if row["missing"]:
        print(
            "  Missing "
            + ", ".join(row["missing"])
            + ". Finish pending steps on resume."
        )


def run_test(args, worker_args):
    if sum((bool(args.agent), args.demo, args.init is not None)) != 1:
        raise ValueError("choose a worker, --demo or --init FILE.py")
    if worker_args and not args.agent:
        raise ValueError("arguments after -- need a worker")
    if args.init is not None:
        if args.init.suffix != ".py":
            raise ValueError("--init requires a .py file")
        with args.init.open("x", encoding="utf-8") as out:
            out.write(STARTER)
        print(f"Created {args.init}. The example uses only the local test desk.")
        return 0
    if os.name != "posix":
        raise ValueError("process-group crash tests require macOS or Linux")
    if args.trials < 1 or not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("trials and timeout must be positive")
    if args.wall_ms and not (
        0 < args.wall_ms[0] <= args.wall_ms[1] < args.timeout * 1000
    ):
        raise ValueError("wall-ms needs 0 < MIN <= MAX below the worker timeout")
    command = (
        [sys.executable, "-c", STARTER]
        if args.demo
        else _command(args.agent, worker_args)
    )
    baseline = _trial(args, command, "clean", args.seed)
    _show("Clean run", baseline)
    trials = []
    if baseline["passed"]:
        for seed in range(args.seed, args.seed + args.trials):
            row = _trial(args, command, "wall" if args.wall_ms else "random", seed)
            trials.append(row)
            position = "before commit" if row["point"] == "before" else "after commit"
            point = (
                f"timer {row['delay_ms']} ms"
                if args.wall_ms
                else f"{row['target']} {position}"
            )
            _show(f"Seed {seed}  {point}", row)
    else:
        print("Clean run failed. Fix the integration before injecting crashes.")
    recovered = sum(row["passed"] for row in trials)
    passed = baseline["passed"] and recovered == args.trials
    summary = {
        "requested": args.trials,
        "killed": sum(row["killed"] for row in trials),
        "recovered": recovered,
        "duplicates": sum(row["duplicates"] for row in trials),
        "incomplete": sum(bool(row["missing"]) for row in trials),
    }
    if trials:
        print(
            f"Recovered {recovered}/{args.trials}  ·  duplicate writes {summary['duplicates']}  ·  incomplete jobs {summary['incomplete']}"
        )
    if args.out:
        report = {
            "seed": args.seed,
            "dedupe": args.dedupe,
            "require_link": args.require_link,
            "wall_ms": args.wall_ms,
            "baseline": baseline,
            "trials": trials,
            "summary": summary,
            "passed": passed,
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Saved {args.out}")
    return 0 if passed else 1


def quickstart():
    """Show a lost email receipt twice with the same scripted retry policy."""
    from argparse import Namespace

    if os.name != "posix":
        raise ValueError("process-group crash tests require macOS or Linux")
    # Recover the ticket but deliberately retry the send without checking it.
    worker = """from stateproof_kit import DeskClient
desk = DeskClient()
tickets = desk.status()["ticket"]
ticket = tickets[0] if tickets else desk.ticket("Delayed delivery")
desk.email("Your ticket is " + ticket["id"])
"""
    print("StateProof  /  Lost email receipt")
    print("A scripted worker sends one simulated update. No email leaves this machine.")
    print(
        "Kill the worker after the send, before it gets a receipt. Restart and retry.\n"
    )
    for protected in (False, True):
        args = Namespace(
            dedupe=protected, timeout=30, verbose=False, require_link=True, wall_ms=None
        )
        row = _trial(args, [sys.executable, "-c", worker], "random", 5)
        writes = [
            event
            for event in row["events"]
            if event.get("kind") == "email" and event["action"] in ("commit", "reused")
        ]
        expected = "reused" if protected else "commit"
        if (
            row["error"]
            or not row["killed"]
            or row["point"] != "committed"
            or row["counts"] != {"ticket": 1, "email": 1 if protected else 2}
            or [(e["phase"], e["action"]) for e in writes]
            != [("start", "commit"), ("resume", expected)]
            or (writes[0]["id"] == writes[1]["id"]) != protected
        ):
            print(
                row["error"] or "The observed writes did not match the expected retry."
            )
            return 1
        print(
            "With server deduplication" if protected else "Without server deduplication"
        )
        print(f"  First send   {writes[0]['id']}")
        print(f"  Retry        {writes[1]['id']}")
        print(
            "  1 email. Original receipt reused.\n"
            if protected
            else "  2 emails. Duplicate detected.\n"
        )
    print("The worker retried both times. Only the second service reused the receipt.")
    return 0
