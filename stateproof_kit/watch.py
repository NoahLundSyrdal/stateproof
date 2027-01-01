"""Compare an existing command's clean and restarted workspaces."""

import argparse
import hashlib
import json
import math
import os
import shlex
import shutil
import signal
import stat
import subprocess
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from .readiness_report import render_html, render_junit
from .watch_api import Simulator, configure
from .watch_http import services as http_services

SKIP = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".env",
    "stateproof-report",
}


def _skip(name):
    return name in SKIP or name.startswith(".env.")


def _ignored(folder, names):
    return {name for name in names if _skip(name)}


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(256 * 1024), b""):
            h.update(block)
    return path.stat().st_size, h.digest()


def _snapshot(root):
    """Never follow a worker-created link to read another tree."""
    files = {}

    def fail(exc):
        raise exc

    for folder, dirs, names in os.walk(root, onerror=fail):
        path = Path(folder)
        dirs[:] = [d for d in dirs if not _skip(d)]
        for name in [*dirs, *names]:
            item = path / name
            rel = item.relative_to(root).as_posix()
            if _skip(name):
                continue
            if item.is_symlink():
                # Preserve local package links such as node_modules/.bin.
                if item.readlink().is_absolute() or not item.resolve().is_relative_to(
                    root
                ):
                    raise ValueError(
                        f"Link {rel} leaves the project. Use a self-contained test directory."
                    )
                continue
            if name in dirs:
                continue
            if not item.is_file():
                raise ValueError(f"Expected a regular file at {rel}.")
            files[rel] = _digest(item)
    return files


def _changes(before, after):
    return sorted(
        k for k in before.keys() | after.keys() if before.get(k) != after.get(k)
    )


def _environment(root, names):
    env = {
        k: os.environ[k]
        for k in ("PATH", "LANG", "LC_ALL", "TZ", *names)
        if k in os.environ
    }
    for key in ("HOME", "TMPDIR"):
        folder = root / key
        folder.mkdir()
        env[key] = str(folder)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _launch(command, cwd, env, args, trial, phase, trigger=None):
    """Supervise the command and its children. A missed kill cannot count as a pass."""
    trial["events"].append({"worker": phase, "event": "started"})
    stream = None if args.verbose else subprocess.DEVNULL
    for name in args.http:
        command = [token.replace("{" + name + "}", env[name]) for token in command]
    if args.stripe:
        command = configure(command)
    if args.offline:
        command = args.offline.launch(command, cwd.parent, env, phase)
    started = monotonic()
    capture = args.stdout and phase in ("clean", "resume")
    output = (cwd.parent / "stdout").open("xb") if capture else None
    try:
        proc = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=output or stream,
            stderr=stream,
        )
    finally:
        if output:
            output.close()
    try:
        while proc.poll() is None:
            elapsed = monotonic() - started
            if elapsed >= args.timeout:
                raise RuntimeError(f"{phase} timed out after {args.timeout:g}s.")
            if args.offline:
                args.offline.poll()
            if trigger:
                reason = trigger(elapsed)
                if reason:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    if proc.wait() == -signal.SIGKILL:
                        trial["kills"] += 1
                        trial["events"].append(
                            {
                                "worker": phase,
                                "event": "SIGKILL",
                                "step": reason,
                                "ms": round(elapsed * 1000),
                            }
                        )
                        print(
                            f"Interrupted at {round(elapsed * 1000)} ms ({reason}).",
                            flush=True,
                        )
                        return elapsed
                    break
            sleep(0.005)
        if args.offline:
            args.offline.poll()
        if proc.returncode:
            raise RuntimeError(
                f"{phase} exited with code {proc.returncode}. Try --verbose."
            )
        if trigger and args.api:
            raise RuntimeError(
                "No crash injected. The worker exited before the selected simulated API write."
            )
        if trigger:
            raise RuntimeError(
                "No crash injected. The command exited before the trigger. Try a longer task or an earlier --after file."
            )
        trial["events"].append({"worker": phase, "event": "exited successfully"})
        return monotonic() - started
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def _trigger(work, before, changed, after, duration):
    # Prefer a visible effect over killing a worker during startup.
    targets = [after] if after else changed
    original = {}
    for name in targets:
        if name in before:
            info = (work / name).stat()
            original[name] = (info.st_size, info.st_mtime_ns)

    def check(elapsed):
        for name in targets:
            path = work / name
            try:
                info = path.stat()
            except FileNotFoundError:
                if name in original and not after:
                    return f"removed {name}"
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            if (info.st_size, info.st_mtime_ns) != original.get(name) and (
                info.st_size or after
            ):
                return f"write to {name}"
        if not after and elapsed >= duration * 0.6:
            return "60% of clean runtime, no output change observed yet"
        return None

    return check


def _difference(clean, recovered, name, restart):
    a, b = clean.get(name), recovered.get(name)
    if a is None:
        return f"Unexpected file after restart: {name}"
    if b is None:
        return f"Missing after restart: {name}"
    if a[0] and b[0] == 2 * a[0]:
        with (restart / name).open("rb") as f:
            for _ in range(2):
                h = hashlib.sha256()
                remaining = a[0]
                while remaining:
                    part = f.read(min(remaining, 256 * 1024))
                    if not part:
                        raise RuntimeError("Output changed while comparing files.")
                    h.update(part)
                    remaining -= len(part)
                if h.digest() != a[1]:
                    break
            else:
                return f"Duplicate output in {name}. Found two exact copies of the clean result."
    return (
        f"Different after restart: {name} (clean {a[0]} bytes, recovered {b[0]} bytes)"
    )


def _trial(scenario):
    return {
        "scenario": scenario,
        "repeat": int(scenario != "clean"),
        "passed": False,
        "errors": [],
        "kills": 0,
        "events": [],
        "duration_ms": 0,
    }


def _compare(args, command, root, report, services):
    source = Path.cwd().resolve()
    if root.is_relative_to(source):
        raise ValueError(
            "Run from a project directory outside the temporary workspace."
        )
    clean = root / "clean" / "project"
    restart = root / "restart" / "project"
    shutil.copytree(source, clean, symlinks=True, ignore=_ignored)
    before = _snapshot(clean)
    shutil.copytree(clean, restart, symlinks=True)
    trial = report["baseline"]
    start = monotonic()
    try:
        env = _environment(clean.parent, args.env)
        if args.api:
            api = services.enter_context(Simulator(args, trial, env))
        duration = _launch(command, clean, env, args, trial, "clean")
        if args.discover:
            if not args.offline.routes:
                raise RuntimeError(
                    "No supported HTTP calls observed. Check the client and task."
                )
            trial["passed"] = report["passed"] = True
            return
        if args.offline and not api.effects:
            raise RuntimeError(
                "No simulated write observed. There is no crash point to test."
            )
        if args.api:
            control = api.finish()
            print(
                f"Clean run committed {len(control)} simulated API operation(s).",
                flush=True,
            )
        reference = _snapshot(clean)
        changed = _changes(before, reference)
        if args.expect:
            for name in args.expect:
                if name not in changed or name not in reference:
                    raise RuntimeError(f"Clean run did not create or change {name}.")
        if args.stdout:
            stdout = _digest(clean.parent / "stdout")
            if not stdout[0]:
                raise RuntimeError("Clean run produced no stdout.")
        if not changed and not args.verify and not args.stdout and not args.api:
            raise RuntimeError(
                "No observable file changes. Use --stdout for deterministic text or --verify with an existing test command."
            )
        compare = args.expect or (
            [] if args.verify or args.stdout or args.api else changed
        )
        for name in compare:
            trial["events"].append(
                {"worker": "clean", "event": "changed", "step": name}
            )
        if args.verify:
            _launch(args.verify, clean, env, args, trial, "clean verifier")
        trial["passed"] = True
        trial["duration_ms"] = round((monotonic() - start) * 1000)
        print(
            f"Clean run passed in {duration:.2f}s. {len(changed)} file change(s).",
            flush=True,
        )
        trial = _trial("restart")
        report["trials"].append(trial)
        start = monotonic()
        env = _environment(restart.parent, args.env)
        if args.api:
            api = services.enter_context(Simulator(args, trial, env))
            trigger = api.trigger
        else:
            trigger = _trigger(restart, before, changed, args.after, duration)
        _launch(command, restart, env, args, trial, "start", trigger)
        if args.api:
            api.resume()
        _launch(args.resume or command, restart, env, args, trial, "resume")
        if args.api:
            effects = api.finish(control)
            print(
                f"Simulated commits: {len(control)} clean, {len(effects)} with restart.",
                flush=True,
            )
        if args.stdout:
            if _digest(restart.parent / "stdout") != stdout:
                trial["errors"].append("Restart stdout differed from the clean result.")
            else:
                trial["events"].append({"worker": "resume", "event": "stdout matched"})
        if compare:
            recovered = _snapshot(restart)
            differences = set(_changes(reference, recovered))
            if args.expect:
                differences.intersection_update(args.expect)
            for name in sorted(set(compare) | set(differences)):
                mismatch = name in differences
                trial["events"].append(
                    {
                        "worker": "resume",
                        "event": "mismatch" if mismatch else "match",
                        "step": name,
                    }
                )
                if mismatch:
                    trial["errors"].append(
                        _difference(reference, recovered, name, restart)
                    )
        if args.verify:
            _launch(args.verify, restart, env, args, trial, "resume verifier")
        trial["passed"] = not trial["errors"]
    except RuntimeError as exc:
        trial["errors"].append(str(exc))
    finally:
        trial["duration_ms"] = round((monotonic() - start) * 1000)
    report["passed"] = trial["passed"]
    report["scenarios"][0].update(
        total=len(report["trials"]), passed=int(report["passed"])
    )
    for error in trial["errors"]:
        print(error)


def _path(value):
    p = Path(value)
    if (
        p.is_absolute()
        or ".." in p.parts
        or not p.parts
        or any(_skip(part) for part in p.parts)
    ):
        raise argparse.ArgumentTypeError("use a relative file in the project")
    return p.as_posix()


def run(argv):
    parser = argparse.ArgumentParser(
        prog="stateproof watch",
        description="Crash and restart a local command in copies of this project. Use only disposable test services. Network calls may repeat.",
        epilog="Example: stateproof watch -- python agent.py",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--auto",
        action="store_true",
        help="mock supported Python HTTP clients and Node fetch offline, then crash and restart",
    )
    mode.add_argument(
        "--discover",
        action="store_true",
        help="list observed HTTP calls in a single offline run, without a recovery verdict",
    )
    parser.add_argument(
        "--responses",
        type=Path,
        help="offline JSON responses keyed by METHOD and full URL",
    )
    parser.add_argument(
        "--api",
        dest="endpoints",
        action="append",
        default=[],
        metavar="NAME[=JSON]",
        help="point a base URL variable at a local HTTP simulator, optionally using a fixture file (repeatable)",
    )
    parser.add_argument(
        "--dedupe-header",
        metavar="HEADER",
        help="simulate deduplication for generic APIs by this request header",
    )
    parser.add_argument(
        "--stripe",
        action="store_true",
        help="simulate Stripe payments and refunds locally",
    )
    parser.add_argument(
        "--resend", action="store_true", help="simulate Resend email locally"
    )
    parser.add_argument(
        "--crash-on",
        type=int,
        metavar="N",
        help="kill after simulated API commit N, before its reply (default 1)",
    )
    parser.add_argument(
        "--after",
        type=_path,
        metavar="FILE",
        help="require a write to this file before killing",
    )
    parser.add_argument(
        "--expect",
        type=_path,
        action="append",
        metavar="FILE",
        help="compare only this changed output (repeatable)",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="compare nonempty final stdout instead of every file",
    )
    parser.add_argument(
        "--resume", metavar="COMMAND", help="restart with this quoted command instead"
    )
    parser.add_argument(
        "--verify",
        metavar="COMMAND",
        help="check both results with existing tests instead of comparing every byte",
    )
    parser.add_argument(
        "--env",
        action="append",
        default=[],
        metavar="NAME",
        help="forward a named environment variable",
    )
    parser.add_argument(
        "--timeout", type=float, default=120, help="seconds per process"
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="save HTML, JSON and JUnit in stateproof-report/",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="show potentially sensitive command output",
    )
    parser.add_argument(
        "command", nargs=argparse.REMAINDER, help="-- COMMAND [ARG ...]"
    )
    args = parser.parse_args(argv)
    args.offline = None
    if args.auto or args.discover:
        from .watch_auto import Offline

        if args.stripe or args.resend or args.endpoints:
            parser.error("offline mocks and local API servers must run separately")
        if args.discover and (
            args.ci
            or args.verify
            or args.expect
            or args.resume
            or args.stdout
            or args.crash_on is not None
        ):
            parser.error(
                "--discover lists calls only. Use --auto for recovery checks and CI"
            )
        args.offline = Offline(args)
    elif args.responses:
        parser.error("--responses requires --auto or --discover")
    args.http = http_services(args)
    args.api = args.stripe or args.resend or bool(args.http) or bool(args.offline)
    if args.api and args.after:
        parser.error("choose an API crash or a file trigger, not both")
    if args.crash_on is not None and (not args.api or args.crash_on < 1):
        parser.error(
            "--crash-on requires --auto, --api, --stripe or --resend and a positive index"
        )
    args.crash_on = args.crash_on or 1
    if os.name != "posix":
        parser.error("watch needs macOS or Linux process groups")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("timeout must be positive")
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error(
            "supply a command, for example: stateproof watch -- python agent.py"
        )
    for key in ("resume", "verify"):
        value = getattr(args, key)
        if value is not None:
            parts = shlex.split(value)
            if not parts:
                parser.error(f"--{key} needs a command")
            setattr(args, key, parts)
    if any(k not in os.environ for k in args.env):
        parser.error("a variable requested with --env is missing")
    checks = [f"simulated {name}" for name in args.http]
    if args.offline:
        checks.append("offline HTTP mocks")
    if args.stripe:
        checks.append("simulated Stripe")
    if args.resend:
        checks.append("simulated Resend")
    if args.expect:
        checks.append("selected files")
    if args.verify:
        checks.append("existing tests")
    if args.stdout:
        checks.append("stdout")
    scope = " and ".join(checks) or "file contents"
    report = {
        "workflow": f"Local command · {scope}",
        "passed": False,
        "baseline": _trial("clean"),
        "repeats": 1,
        "scenarios": [
            {
                "id": "restart",
                "label": "Crash and restart",
                "hint": "Check retry and resume behavior. For variable outputs use --verify with an existing test.",
            }
        ],
        "trials": [],
    }
    if args.api:
        report["scenarios"][0].update(
            label=f"Crash after API commit {args.crash_on}",
            hint="Persist a stable idempotency key per action and reuse it on retry. Check that every selected SDK uses the local service.",
        )
        if args.http or args.offline:
            policy = (
                f"deduplicate by {args.dedupe_header}"
                if args.dedupe_header
                else "count each write"
            )
            report["scenarios"][0]["hint"] = (
                "Check the retry policy and the real service’s deduplication rules before modeling key reuse."
            )
            report["workflow"] += f" · HTTP default: {policy}"
            print(
                f"Generic HTTP default: {policy}. Fixture rules can override it.",
                flush=True,
            )
        if not args.offline:
            print(
                "Using local API simulators. Only configured calls are covered.",
                flush=True,
            )
    if args.offline:
        print(
            "Offline test. Only calls made through supported clients on this run are visible.",
            flush=True,
        )
    else:
        print(
            "Testing in project copies. Commands can make real external calls. Use test services only.",
            flush=True,
        )
    with (
        TemporaryDirectory(prefix="stateproof-watch-") as folder,
        ExitStack() as services,
    ):
        _compare(args, command, Path(folder).resolve(), report, services)
    if args.discover:
        print(
            f"{len(args.offline.routes)} distinct HTTP routes observed. No recovery test run."
        )
        return 0 if report["passed"] else 1
    if args.ci:
        base = Path("stateproof-report")
        base.mkdir(exist_ok=True)
        for name, content in (
            ("index.html", render_html(report)),
            ("report.json", json.dumps(report, indent=2) + "\n"),
            ("junit.xml", render_junit(report)),
        ):
            target = base / name
            if base.is_symlink() or target.is_symlink():
                raise ValueError("report paths must not be symlinks")
            target.write_text(content, encoding="utf-8")
        print(f"Report saved to {base / 'index.html'}")
    if report["passed"]:
        print(
            f"PASS · Clean and restarted runs passed ({scope}). Live services are unverified."
        )
        return 0
    print("FAIL · Recovery was not verified.")
    return 1
