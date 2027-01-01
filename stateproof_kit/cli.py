import argparse
import sys
from importlib.metadata import entry_points
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Sequence

from .adapter import RuntimeAdapter
from .recovery import Checkpoint, demo
from .oracle import OracleServer
from .report import write_matrix
from .spec import FaultType, ScenarioId, ScenarioResult, ScenarioRunContext
from .verifier import SCENARIOS, verify_scenario


def load_adapters() -> dict[str, RuntimeAdapter]:
    from .adapters import ADAPTERS

    adapters: dict[str, RuntimeAdapter] = {name: factory() for name, factory in ADAPTERS.items()}
    for plugin in entry_points(group="stateproof.adapters"):
        adapter = plugin.load()()
        if adapter.name in adapters:
            raise ValueError(f"duplicate adapter name: {adapter.name}")
        adapters[adapter.name] = adapter
    return adapters


def run_scenario(adapter: RuntimeAdapter, scenario: ScenarioId) -> ScenarioResult:
    started = monotonic()
    spec = SCENARIOS[scenario]
    oracle = OracleServer()
    if spec.fault == FaultType.F3_RESPONSE_LOSS:
        for intent in spec.intents:
            oracle.configure_response_loss(intent)
    elif spec.fault == FaultType.F4_CONCURRENT_RESUME:
        for intent in spec.intents:
            oracle.require_approval(intent)

    checks = []
    error = None
    try:
        with TemporaryDirectory(prefix="stateproof-") as workdir:
            context = ScenarioRunContext(Path(workdir), oracle.start(), scenario)
            outcome = getattr(adapter, f"run_{scenario.value}")(context)
            checks = verify_scenario(scenario, outcome, oracle.audit())
            error = outcome.error
    except NotImplementedError as exc:
        error = f"NOT RUN: {exc or 'scenario unsupported by this adapter'}"
    except Exception as exc:
        error = f"INVALID: {type(exc).__name__}: {exc}"
    finally:
        oracle.stop()

    return ScenarioResult(
        adapter.name, scenario, spec.fault, checks,
        bool(checks) and error is None and all(check.passed for check in checks),
        (monotonic() - started) * 1000, error,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stateproof-kit", description="Agent runtime recovery conformance kit")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("watch", help="crash-test an existing command without editing the agent")
    commands.add_parser("quickstart", help="compare a lost email receipt with and without deduplication")
    commands.add_parser("init", help="generate a workflow contract and a test worker")
    commands.add_parser("check", help="run the readiness suite or --demo")
    checkout = commands.add_parser("checkout", help="crash-test a $35 refund when the first status lookup is stale")
    checkout.add_argument("agent", nargs="?", help="worker executable or .py file (defaults to offline demo)")
    checkout.add_argument("--init", type=Path, metavar="FILE.py", help="create an editable refund worker")
    checkout.add_argument("--out", type=Path, help="save service events and outcomes to JSON")
    checkout.add_argument("--timeout", type=float, default=120, help="seconds per worker process")
    checkout.add_argument("--verbose", action="store_true", help="show potentially sensitive worker output")
    test = commands.add_parser("test", help="run readiness checks with -- COMMAND, or a legacy desk test",
        epilog="Run stateproof test in a configured project, or use -- COMMAND for another worker.")
    test.add_argument("agent", nargs="?", help="executable or Python file (put its arguments after --)")
    test.add_argument("--demo", action="store_true", help="run a working offline example")
    test.add_argument("--init", type=Path, metavar="FILE.py", help="create an editable Python example")
    test.add_argument("--trials", type=int, default=5, help="crash trials after one clean run (default 5)")
    test.add_argument("--seed", type=int, default=3, help="first crash seed (default 3)")
    test.add_argument("--timeout", type=float, default=120, help="seconds per worker process (default 120)")
    test.add_argument("--dedupe", action="store_true", help="enable server-side deduplication")
    test.add_argument("--wall-ms", type=int, nargs=2, metavar=("MIN", "MAX"), help="instead interrupt after a random elapsed time in milliseconds")
    test.add_argument("--require-link", action="store_true", help="require the sent email to contain the actual ticket ID")
    test.add_argument("--verbose", action="store_true", help="show worker output, which may contain sensitive data")
    test.add_argument("--out", type=Path, help="save the result and local service events to JSON")
    commands.add_parser("desk-mcp", help="serve the current test desk over MCP stdio")
    commands.add_parser("list", help="list adapters and scenarios")
    run = commands.add_parser("run", help="run selected conformance scenarios")
    run.add_argument("--adapters", nargs="+", default=["all"])
    run.add_argument("--scenarios", nargs="+", choices=["all", *(item.value for item in ScenarioId)], default=["all"])
    run.add_argument("--out", type=Path, default=Path("results"))
    commands.add_parser("simulator", help="open the offline invoice simulation in a browser")
    replay = commands.add_parser("replay", help="kill and restart workers against a synthetic invoice ledger")
    replay.add_argument("--full", action="store_true", help="include controls and the Agents SDK fixture")
    replay.add_argument("--repeats", type=int, default=1)
    replay.add_argument("--out", type=Path, help="write the receipt and key trace as JSON")
    commands.add_parser("demo", help="lose and recover a temporary draft offline")
    for name, help_text in (("save", "checkpoint a directory"), ("restore", "recover into a new directory")):
        action = commands.add_parser(name, help=help_text)
        action.add_argument("directory", type=Path)
        action.add_argument("--store", type=Path, required=True, help="durable directory unique to this job")
        if name == "restore":
            action.add_argument("--ref", help="specific snapshot ID (default: latest)")
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["watch"]:
        from .watch import run as watch

        try:
            return watch(argv[1:])
        except (OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc))
    # Keep the original desk syntax (test worker.py -- args) working.
    if argv and argv[0] in ("init", "test", "check"):
        before = argv[1:argv.index("--")] if "--" in argv else argv[1:]
        desk_flags = {"--demo", "--init", "--trials", "--wall-ms", "--require-link", "--dedupe", "--seed"}
        suite_flags = {"--workflow", "--scenario", "--repeats", "--verify", "--html", "--junit", "--ci"}
        flags = {opt.partition("=")[0] for opt in before}
        ready = argv[0] != "test" or bool(flags & suite_flags)
        if not ready and not flags & desk_flags:
            # Legacy desk tests supply a positional worker before the separator.
            ready = bool(flags & {"--help", "-h"}) or test.parse_args(before).agent is None
        if ready:
            from .readiness_run import init, run as check

            try:
                return init(argv[1:]) if argv[0] == "init" else check(argv[1:], argv[0])
            except (OSError, ValueError, RuntimeError) as exc:
                parser.error(str(exc))
    worker_args = []
    if argv[:1] in (["test"], ["checkout"]) and "--" in argv:
        end = argv.index("--")
        argv, worker_args = argv[:end], argv[end + 1:]
    args = parser.parse_args(argv)
    try:
        if args.command == "checkout":
            from .checkout import run_checkout

            return run_checkout(args, worker_args)
        if args.command == "quickstart":
            from .plug import quickstart

            return quickstart()
        if args.command == "desk-mcp":
            import os
            from .desk import serve_mcp

            url = os.environ.get("STATEPROOF_URL")
            if not url:
                raise ValueError("desk-mcp needs STATEPROOF_URL from a running test")
            serve_mcp(url)
            return 0
        if args.command == "test":
            from .plug import run_test

            return run_test(args, worker_args)
        if args.command == "simulator":
            import webbrowser

            page = Path(__file__).with_name("simulator.html").resolve()
            if not page.is_file():
                raise FileNotFoundError(page)
            print(page.as_uri())
            webbrowser.open(page.as_uri())
            return 0
        if args.command == "replay":
            from .replay import run as replay_invoices

            return replay_invoices(args.repeats, args.out, args.full)
        if args.command == "demo":
            demo()
            return 0
        if args.command in {"save", "restore"}:
            job = Checkpoint(args.store)
            print(job.save(args.directory) if args.command == "save" else job.restore(args.directory, args.ref))
            return 0
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    adapters = load_adapters()
    if args.command == "list":
        print("Adapters:")
        for name, adapter in sorted(adapters.items()):
            print(f"  {name} ({adapter.version})")
        if not adapters:
            print("  (none registered)")
        print("Scenarios:")
        for item in ScenarioId:
            print(f"  {item.value}: {item.name}")
        return 0

    for option in (args.adapters, args.scenarios):
        if "all" in option and option != ["all"]:
            run.error("all cannot be combined with explicit selections")
    if not adapters:
        run.error("no runtime adapters are registered")
    adapter_names = sorted(adapters) if args.adapters == ["all"] else list(dict.fromkeys(args.adapters))
    unknown = set(adapter_names) - adapters.keys()
    if unknown:
        run.error(f"unknown adapters: {', '.join(sorted(unknown))}")
    scenarios = list(ScenarioId) if args.scenarios == ["all"] else list(map(ScenarioId, dict.fromkeys(args.scenarios)))
    results = [run_scenario(adapters[name], scenario) for name in adapter_names for scenario in scenarios]
    write_matrix(results, args.out)
    print(f"Wrote {args.out / 'matrix.json'} and {args.out / 'matrix.md'}")
    return 0 if all(result.passed for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
