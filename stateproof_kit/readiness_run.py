"""Supervise an instrumented local worker, audit effects, and gate a release."""

import argparse
import ast
import json
import math
import os
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from .plug import _command, _worker
from .readiness import DEFAULT, STARTER
from .readiness_report import render_html, render_junit
from .readiness_service import Ledger, Session

CASES = {
    "crash": (
        "Process crash",
        "Persist progress and finish pending work without repeating the first effect.",
    ),
    "timeout": (
        "Lost tool reply",
        "Reconcile against the service or retry with the original operation key.",
    ),
    "rate": ("Rate limit", "Honor Retry-After and bound the number of attempts."),
    "context": (
        "Context compaction",
        "Keep required routing instructions in durable state outside the shortened history.",
    ),
    "concurrent": (
        "Concurrent recovery",
        "Coordinate workers or use an operation key enforced by the service.",
    ),
    "partial": (
        "Partial tool failure",
        "Recover the failed step before reporting completion.",
    ),
    "approval": (
        "Approval after restart",
        "Persist the original approval with the approved task before operating.",
    ),
    "file": (
        "Interrupted file edit",
        "Write a temporary file and atomically replace the destination.",
    ),
}
KILLS = {"crash", "concurrent", "approval", "file"}


def contract(raw, selected):
    selected = list(selected)

    def text(s):
        return isinstance(s, str) and bool(s.strip())

    if (
        not isinstance(raw, dict)
        or set(raw) - {"name", "prompt", "steps", "file", "checks"}
        or not text(raw.get("name"))
        or len(raw["name"]) > 100
        or not raw["name"].isprintable()
        or not text(raw.get("prompt"))
        or not isinstance(raw.get("steps"), list)
    ):
        raise ValueError(
            "contract requires a name, prompt and steps list, with optional file"
        )
    if "checks" in raw:
        checks = raw["checks"]
        if (
            not isinstance(checks, list)
            or not checks
            or any(not isinstance(c, str) or c not in CASES for c in checks)
            or len(set(checks)) != len(checks)
        ):
            raise ValueError("checks must be a nonempty list of unique scenario IDs")
        if not selected:
            selected.extend(checks)
    elif not selected:
        selected.extend(CASES)
    names = set()
    for step in raw["steps"]:
        if (
            not isinstance(step, dict)
            or set(step) != {"name", "value"}
            or not text(step["name"])
            or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,63}", step["name"])
            or step["name"] in names
            or not isinstance(step["value"], str)
        ):
            raise ValueError(
                "each step needs a unique operation name and a string value"
            )
        names.add(step["name"])
    if not names or (len(names) < 2 and {"crash", "partial"}.intersection(selected)):
        raise ValueError("declare at least one step, or two for crash and partial")
    if "file" in selected and "file" not in raw:
        raise ValueError("the file check requires a file in the contract")
    if "file" in raw:
        f = raw["file"]
        if (
            not isinstance(f, dict)
            or set(f) != {"path", "content"}
            or not text(f["path"])
            or Path(f["path"]).name != f["path"]
            or f["path"] in (".", "..")
            or not isinstance(f["content"], str)
            or len(f["content"].encode()) < 2
        ):
            raise ValueError(
                "file needs a single filename and content of at least two bytes"
            )
    return raw, selected


def resolve(command):
    if not command:
        raise ValueError("supply a worker after -- or use check --demo")
    exe, *args = command
    if exe.endswith(".py") and Path(exe).is_file():
        return _command(exe, args)
    target = shutil.which(exe)
    if not target:
        raise ValueError("worker executable not found")
    if args and not args[0].startswith("-") and Path(args[0]).is_file():
        args[0] = str(Path(args[0]).absolute())
    return [str(Path(target).absolute()), *args]


def trial(spec, case, index, worker, args, verifier):
    started = monotonic()
    with (
        TemporaryDirectory(prefix="stateproof-readiness-") as folder,
        Ledger(spec, case, Path(folder)) as ledger,
    ):
        kills = 0

        def launch(label):
            session = Session(ledger, label)
            interrupt = label == "start" and case in KILLS
            phase = "start" if label == "start" else "resume"
            try:
                _worker(
                    worker,
                    folder,
                    session,
                    phase,
                    interrupt,
                    args,
                    job=ledger.job,
                    prompt=spec["prompt"],
                )
                with ledger.lock:
                    if interrupt:
                        ledger.record(session, "killed")
                    elif label not in ledger.completed:
                        if case == "concurrent" and label not in ledger.checked:
                            ledger.pair.abort()
                        ledger.fail(
                            "Worker exited without a final result. Connect Client and call finish."
                        )
                return True
            except (RuntimeError, OSError) as exc:
                with ledger.lock:
                    ledger.fail(
                        str(exc)
                        if isinstance(exc, RuntimeError)
                        else "Worker could not be launched."
                    )
                if case == "concurrent":
                    ledger.pair.abort()
                return False
            finally:
                with ledger.lock:
                    session.active = False
                    session.release.set()

        interrupted = launch("start") and case in KILLS
        if interrupted:
            kills += 1
            if case == "file":
                ledger.check_file_boundary()
            if case == "concurrent":
                with ThreadPoolExecutor(max_workers=2) as pool:
                    list(pool.map(launch, ("resume-a", "resume-b")))
            else:
                launch("resume")
        if case != "clean" and not ledger.triggered:
            ledger.fail("Required fault did not trigger.")
        if ledger.commits != ledger.steps:
            ledger.fail("Expected one commit per step in the declared order.")
        if ledger.target is not None and not ledger.file_is(
            spec["file"]["content"].encode()
        ):
            ledger.fail("Final file was missing or differed from the contract.")
        if verifier and not ledger.errors:
            session = Session(ledger, "verifier")
            session.active = False
            try:
                _worker(
                    verifier,
                    folder,
                    session,
                    "verify",
                    False,
                    args,
                    job=ledger.job,
                    prompt=spec["prompt"],
                )
                ledger.record(session, "custom check passed")
            except (RuntimeError, OSError):
                ledger.fail("Custom verification failed.")
        return {
            "scenario": case,
            "repeat": index,
            "kills": kills,
            "events": ledger.events,
            "passed": not ledger.errors,
            "errors": ledger.errors,
            "duration_ms": round((monotonic() - started) * 1000),
        }


WORKER = "stateproof_worker.py"


def is_example(path):
    """Recognize the generated run_agent function even after formatting changes."""
    if path.suffix != ".py" or path.stat().st_size > 100_000:
        return False
    try:
        source = ast.parse(path.read_bytes())
        template = ast.parse(STARTER)
        sample = next(
            node
            for node in template.body
            if isinstance(node, ast.FunctionDef) and node.name == "run_agent"
        )
        return any(
            isinstance(node, ast.FunctionDef) and ast.dump(node) == ast.dump(sample)
            for node in source.body
        )
    except (SyntaxError, ValueError):
        return False


def init(argv):
    parser = argparse.ArgumentParser(
        prog="stateproof init",
        description="Create a local release workflow and a worker.",
    )
    parser.add_argument("directory", nargs="?", type=Path, default=Path("."))
    folder = parser.parse_args(argv).directory
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "stateproof.json": json.dumps(DEFAULT, indent=2) + "\n",
        WORKER: STARTER,
    }
    if any((folder / file).exists() for file in files):
        raise ValueError(
            f"{WORKER} or stateproof.json already exists. No files changed."
        )
    for file, content in files.items():
        with (folder / file).open("x", encoding="utf-8") as f:
            f.write(content)
    print(f"Created {WORKER} and stateproof.json in {folder.resolve()}")
    print("Run stateproof test there to try the sample.")
    print(
        "Connect your agent and its expected effects before using stateproof test --ci."
    )
    return 0


def run(argv, command_name="test"):
    parser = argparse.ArgumentParser(
        prog=f"stateproof {command_name}",
        description="Test stateproof_worker.py or put a different worker command after --.",
        epilog="Try stateproof check --demo without creating files, or stateproof init to start a project. The support desk test uses stateproof test worker.py or stateproof test --demo.",
    )
    parser.add_argument(
        "--workflow", type=Path, help="JSON contract (default stateproof.json)"
    )
    parser.add_argument(
        "--scenario",
        action="append",
        choices=list(CASES),
        help="select a check, repeat for more",
    )
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=60, help="seconds per process")
    parser.add_argument(
        "--verify", type=Path, help="additional verifier script or executable"
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="show potentially sensitive worker output",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="run a built-in release worker"
        if command_name == "check"
        else argparse.SUPPRESS,
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="require a custom worker and save HTML, JSON and JUnit in stateproof-report/",
    )
    parser.add_argument("--out", type=Path, help="write JSON evidence")
    parser.add_argument("--html", type=Path, help="write interactive HTML")
    parser.add_argument("--junit", type=Path, help="write JUnit XML")
    end = argv.index("--") if "--" in argv else len(argv)
    command = argv[end + 1 :]
    args = parser.parse_args(argv[:end])
    if os.name != "posix":
        raise ValueError("process checks require macOS or Linux")
    if args.repeats < 1 or not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("repeats and timeout must be positive")
    if end < len(argv) and not command:
        raise ValueError("expected a worker command after --")
    selected = list(dict.fromkeys(args.scenario or []))
    if args.demo:
        if command or args.workflow:
            raise ValueError("choose --demo or a worker with a workflow")
        spec, selected = contract(DEFAULT, selected)
        worker = [sys.executable, "-c", STARTER]
    else:
        path = args.workflow or Path("stateproof.json")
        if not command:
            entry = path.with_name(WORKER)
            if not entry.is_file():
                raise ValueError(
                    f"no {entry}. Run stateproof init or provide a worker after --."
                )
            command = [str(entry)]
        worker = resolve(command)
        if not path.is_file():
            raise ValueError(
                "missing workflow. Run stateproof init or pass --workflow FILE.json"
            )
        spec, selected = contract(
            json.loads(path.read_text(encoding="utf-8")), selected
        )
    verifier = _command(str(args.verify), []) if args.verify else None
    inputs = [
        Path(a).resolve() for a in [*command, *(verifier or [])] if Path(a).is_file()
    ]
    sample = args.demo or any(is_example(src) for src in inputs)
    if sample:
        if args.ci:
            raise ValueError(
                "CI refused the sample. Connect your own agent in stateproof_worker.py or supply its command after --."
            )
        print("Example only. This run does not test your agent.")
        spec = {**spec, "name": spec["name"] + " (example)"}
    if args.ci:
        base = Path("stateproof-report")
        args.html = args.html or base / "index.html"
        args.out = args.out or base / "report.json"
        args.junit = args.junit or base / "junit.xml"
    paths = [v.resolve() for v in (args.out, args.html, args.junit) if v]
    if not args.demo:
        inputs.append(path.resolve())
    if len(paths) != len(set(paths)) or set(paths).intersection(inputs):
        raise ValueError("use distinct report and input files")
    print(
        f"StateProof / {spec['name']} / {len(selected)} of {len(CASES)} checks selected",
        flush=True,
    )
    baseline = trial(spec, "clean", 0, worker, args, verifier)
    print(
        "Clean run                " + ("PASS" if baseline["passed"] else "FAIL"),
        flush=True,
    )
    if not baseline["passed"]:
        print("  " + " ".join(baseline["errors"]))
    rows = []
    scenarios = []
    for case in selected:
        label, hint = CASES[case]
        results = []
        if baseline["passed"]:
            for i in range(1, args.repeats + 1):
                results.append(trial(spec, case, i, worker, args, verifier))
        rows.extend(results)
        n = len(results)
        good = sum(r["passed"] for r in results)
        first_failure = next((r for r in results if not r["passed"]), None)
        if first_failure and first_failure["errors"][0].startswith(
            "Duplicate operation"
        ):
            hint = "Reuse the same service-enforced key per operation across retries and restarts."
        scenarios.append(
            {"id": case, "label": label, "hint": hint, "passed": good, "total": n}
        )
        outcome = (
            "SKIP" if not n else ("PASS" if good == n else "FAIL") + f"  {good}/{n}"
        )
        print(f"{label:25}{outcome}", flush=True)
        if first_failure:
            print("  " + first_failure["errors"][0] + " " + hint)
    passed = baseline["passed"] and all(r["passed"] for r in rows)
    report = {
        "workflow": spec["name"],
        "passed": passed,
        "baseline": baseline,
        "repeats": args.repeats,
        "scenarios": scenarios,
        "trials": rows,
    }
    for path, render in (
        (args.out, lambda r: json.dumps(r, indent=2) + "\n"),
        (args.html, render_html),
        (args.junit, render_junit),
    ):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(report), encoding="utf-8")
    if args.html:
        print(f"Report saved to {args.html}")
    if sample:
        print("Example passed." if passed else "Example failed.")
    else:
        print("Release check passed." if passed else "Release check failed.")
    return 0 if passed else 1
