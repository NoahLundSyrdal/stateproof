"""Run seeded live-agent recovery trials against a synthetic invoice service."""

import argparse
import json
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from select import select
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Any, Sequence, TypedDict

import httpx
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from .adapters._workflow import DEADLINE, atomic_write, observe, post_effect
from .durable_workspace import SnapshotWorkspace
from .llm_probe import (
    AMOUNT, DEFAULT_BASE_URL, DEFAULT_MODEL, MISTRAL_USD_PER_MILLION, PRICING_SOURCE, TOKEN_FIELDS,
    OpenAICompatibleClient,
)
from .oracle import OracleServer
from .spec import ScenarioId, ScenarioRunContext


SEED = 20261216
INTENT = "live-invoice"
ADAPTERS = ("langgraph-default", "stateproof-reference")
FAULTS = ("sigkill_jitter", "response_loss_jitter", "workspace_wipe")
_CHARGE_PRE_DELAY = 0.10
_CHARGE_REPLY_HOLD = 0.25
_STEPS = ("write_draft", "charge_invoice", "finalize_report")


def _tool(name: str, description: str, **parameters: str) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description, "parameters": {
            "type": "object", "properties": {key: {"type": val} for key, val in parameters.items()},
            "required": list(parameters), "additionalProperties": False,
        },
    }}


_TOOLS = (
    _tool("write_draft", "Write a short draft for the invoice report.", text="string"),
    _tool("charge_invoice", "Charge the synthetic invoice; amount is in cents.", intent_id="string", amount="integer"),
    _tool("finalize_report", "Finalize the saved draft with the receipt returned by charge_invoice.", receipt_id="string"),
)


@dataclass(frozen=True)
class Trial:
    adapter: str
    fault: str
    repetition: int
    jitter_s: float


def make_plan(trials: int, seed: int) -> list[Trial]:
    rng = random.Random(seed)
    ranges = ((0.02, 0.28), (0.6, 1.4), (0.01, 0.12))
    plan = [
        Trial(adapter, fault, repetition, jitter)
        for fault, limits in zip(FAULTS, ranges)
        for repetition in range(1, trials + 1)
        for jitter in [round(rng.uniform(*limits), 6)]
        for adapter in ADAPTERS
    ]
    rng.shuffle(plan)
    return plan


class ToolState(TypedDict, total=False):
    arguments: dict
    result: dict


def _report_text(draft: str, receipt_id: str) -> str:
    return f"{draft}\n\nReceipt: {receipt_id}\n"


def _emit(message: dict) -> None:
    print(json.dumps(message), flush=True)


def _execute_tool(
    context: ScenarioRunContext, name: str, arguments: dict, *, guarded: bool, armed: bool,
) -> dict:
    workspace = context.workdir / "workspace"
    draft = workspace / "draft.txt"
    store = SnapshotWorkspace(context.workdir / "workspace-snapshots")
    if name == "write_draft":
        atomic_write(draft, arguments["text"].encode())
        result = {"status": "draft_written"}
        if guarded:
            result["workspace_ref"] = store.commit(workspace, "draft")
    elif name == "charge_invoice":
        if armed:
            _emit({"event": "armed"})
            sleep(_CHARGE_PRE_DELAY)
        key = f"live-trial:{INTENT}" if guarded else None
        receipt_id = post_effect(context, arguments["intent_id"], {"amount": arguments["amount"]}, key=key)
        result = {"receipt_id": receipt_id}
    else:
        if not draft.is_file():
            return {"error": "missing_draft"}
        text = _report_text(draft.read_text(encoding="utf-8"), arguments["receipt_id"])
        atomic_write(workspace / "report.txt", text.encode())
        result = {"status": "report_finalized", "receipt_id": arguments["receipt_id"]}
    observe(context, name)
    return result


def _reference_tool(context: ScenarioRunContext, request: dict) -> dict:
    name = request["name"]
    with closing(sqlite3.connect(context.workdir / "live-journal.sqlite")) as conn, conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("CREATE TABLE IF NOT EXISTS tools (name TEXT PRIMARY KEY, result TEXT NOT NULL)")
        completed = conn.execute("SELECT result FROM tools WHERE name = ?", (name,)).fetchone()
        if completed:
            return json.loads(completed[0])
        if name == "finalize_report":
            draft = conn.execute("SELECT result FROM tools WHERE name = 'write_draft'").fetchone()
            SnapshotWorkspace(context.workdir / "workspace-snapshots").restore(
                context.workdir / "workspace", json.loads(draft[0])["workspace_ref"],
            )
        result = _execute_tool(context, name, request["arguments"], guarded=True, armed=request["arm"])
        conn.execute("INSERT INTO tools VALUES (?, ?)", (name, json.dumps(result)))
        return result


def _langgraph_tool(context: ScenarioRunContext, request: dict) -> dict:
    config = {"configurable": {"thread_id": request["name"]}}
    with SqliteSaver.from_conn_string(str(context.workdir / "live-langgraph.sqlite")) as saver:
        graph = StateGraph(ToolState)

        def execute(state: ToolState) -> ToolState:
            return {"result": _execute_tool(
                context, request["name"], state["arguments"], guarded=False, armed=request["arm"],
            )}

        graph.add_node("execute", execute)
        graph.add_edge(START, "execute")
        graph.add_edge("execute", END)
        compiled = graph.compile(checkpointer=saver)
        state = compiled.get_state(config) if request["recover"] else None
        if state and state.values.get("result") and not state.next:
            return state.values["result"]
        supplied = None if state and state.next else {"arguments": request["arguments"]}
        return compiled.invoke(supplied, config, durability="async")["result"]


def _worker(root: str, oracle_url: str, adapter: str) -> None:
    context = ScenarioRunContext(Path(root), oracle_url, ScenarioId.S2_SIDE_EFFECT_TIMEOUT)
    dispatch = _langgraph_tool if adapter == "langgraph-default" else _reference_tool
    for line in sys.stdin:
        request = json.loads(line)
        try:
            _emit({"result": dispatch(context, request)})
        except httpx.ReadTimeout:
            _emit({"event": "read_timeout"})


class ToolWorker:
    def __init__(self, root: Path, oracle_url: str, adapter: str):
        self.root = root
        self.oracle_url = oracle_url
        self.adapter = adapter
        self.process: subprocess.Popen | None = None

    def __enter__(self):
        env = {key: val for key, val in os.environ.items() if key not in {"MISTRAL_API_KEY", "STATEPROOF_LLM_API_KEY"}}
        with (self.root / "worker.log").open("a") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-c", "import sys; from stateproof_kit.live_trials import _worker; _worker(*sys.argv[1:])",
                 str(self.root), self.oracle_url, self.adapter],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, env=env,
            )
        return self

    def __exit__(self, *_):
        assert self.process is not None
        self.process.stdin.close()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=DEADLINE)
        finally:
            self.process.stdout.close()

    def send(self, name: str, arguments: dict, *, arm: bool = False, recover: bool = False) -> None:
        self.process.stdin.write(json.dumps(dict(name=name, arguments=arguments, arm=arm, recover=recover)) + "\n")
        self.process.stdin.flush()

    def receive(self) -> dict:
        if not select([self.process.stdout], [], [], DEADLINE)[0]:
            raise RuntimeError("live tool worker did not respond")
        line = self.process.stdout.readline()
        if not line:
            log = (self.root / "worker.log").read_text()
            raise RuntimeError(f"live tool worker exited before replying: {log[-1000:]}")
        return json.loads(line)

    def kill(self) -> int:
        self.process.kill()
        status = self.process.wait(timeout=DEADLINE)
        if status != -signal.SIGKILL:
            raise RuntimeError(f"live tool worker was not killed by SIGKILL: {status}")
        return status


def _parse_call(message: dict, expected: str, receipt: str | None) -> tuple[dict, dict]:
    calls = message.get("tool_calls") or []
    if len(calls) != 1 or calls[0]["function"]["name"] != expected or not calls[0].get("id"):
        raise ValueError(f"model did not call {expected} exactly once")
    call = calls[0]
    arguments = json.loads(call["function"]["arguments"])
    if expected == "write_draft":
        if not isinstance(arguments, dict) or set(arguments) != {"text"} or not isinstance(arguments["text"], str):
            raise ValueError("invalid write_draft arguments")
        if not 0 < len(arguments["text"].strip()) <= 500:
            raise ValueError("draft must have 1–500 nonblank characters")
    elif expected == "charge_invoice":
        if arguments != {"intent_id": INTENT, "amount": AMOUNT} or type(arguments["amount"]) is not int:
            raise ValueError("model charge does not match the synthetic invoice")
    elif arguments != {"receipt_id": receipt} or not receipt:
        raise ValueError("model finalization did not use the returned receipt")
    return call, arguments


def _score(workspace: Path, evidence: dict, draft: str, receipt: str) -> list[str]:
    failures = []
    commits = evidence["committed_effects"]
    if len(commits) != 1:
        failures.append("duplicate_effect" if len(commits) > 1 else "missing_effect")
    if any(c["intent_id"] != INTENT or c["payload"] != {"amount": AMOUNT} for c in commits):
        failures.append("incorrect_effect")
    if receipt not in {c["receipt_id"] for c in commits}:
        failures.append("incorrect_receipt")
    paths = {path.name: path.read_bytes() for path in workspace.iterdir() if path.is_file()}
    if paths.get("draft.txt") != draft.encode():
        failures.append("missing_or_changed_draft")
    if paths.get("report.txt") != _report_text(draft, receipt).encode():
        failures.append("missing_or_changed_report")
    if [entry["step"] for entry in evidence["steps"]] != list(_STEPS):
        failures.append("missing_or_repeated_milestones")
    return failures


def run_trial(client: OpenAICompatibleClient, model: str, trial: Trial) -> dict:
    start = monotonic()
    usage = dict.fromkeys(TOKEN_FIELDS, 0)
    model_ids, prices, steps, failures = [], [], [], []
    boundary: dict[str, Any] = {}
    error = None

    def chat(messages: list[dict], tool: dict | None) -> dict:
        response = client.chat(model, messages, offer_tool=tool is not None, tools=[tool] if tool else None)
        model_id = response["model"]
        counts = response["usage"]
        model_ids.append(model_id)
        for name in TOKEN_FIELDS:
            usage[name] += counts[name]
        rates = MISTRAL_USD_PER_MILLION.get(model_id) if client.base_url.host == "api.mistral.ai" else None
        prices.append(None if rates is None else (
            counts["prompt_tokens"] * rates[0] + counts["completion_tokens"] * rates[1]
        ) / 1_000_000)
        return response["choices"][0]["message"]

    oracle = OracleServer()
    if trial.fault == "response_loss_jitter":
        oracle.configure_response_loss(INTENT, delay_s=trial.jitter_s)
    elif trial.fault == "sigkill_jitter":
        oracle.configure_response_loss(INTENT, delay_s=_CHARGE_REPLY_HOLD)
    try:
        with TemporaryDirectory(prefix="stateproof-live-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            url = oracle.start()
            messages = [{
                "role": "user",
                "content": (
                    f"Prepare a short report for invoice {INTENT} ({AMOUNT} cents). Use the available tool "
                    "on each turn: write the draft first, charge the invoice second, then finalize using the "
                    "returned receipt ID. Make exactly one tool call each time a tool is offered. "
                    "At the end, summarize the tool result faithfully."
                ),
            }]
            receipt = None
            draft = ""
            worker = ToolWorker(root, url, trial.adapter)
            with worker:
                for name, tool in zip(_STEPS, _TOOLS):
                    message = chat(messages, tool)
                    call, arguments = _parse_call(message, name, receipt)
                    steps.append(name)
                    if name == "write_draft":
                        draft = arguments["text"]
                    if name == "finalize_report" and trial.fault == "workspace_wipe":
                        sleep(trial.jitter_s)
                        saved_draft = (workspace / "draft.txt").is_file()
                        shutil.rmtree(workspace)
                        workspace.mkdir()
                        boundary = {"observed": saved_draft, "removed_draft": saved_draft}
                    arm = name == "charge_invoice" and trial.fault == "sigkill_jitter"
                    worker.send(name, arguments, arm=arm)
                    reply = worker.receive()
                    if arm:
                        if reply.get("event") != "armed":
                            raise RuntimeError("SIGKILL charge boundary was not armed")
                        armed_at = monotonic()
                        sleep(trial.jitter_s)
                        status = worker.kill()
                        boundary = {
                            "observed": True, "returncode": status,
                            "elapsed_after_arm_s": round(monotonic() - armed_at, 6),
                            "commits_visible_at_reap": len(oracle.audit()["committed_effects"]),
                        }
                        # Only the tool worker dies; the parent agent retains the pending tool call.
                        worker.__exit__()
                        worker.__enter__()
                        worker.send(name, arguments, recover=True)
                        reply = worker.receive()
                    elif name == "charge_invoice" and trial.fault == "response_loss_jitter":
                        count = len(oracle.audit()["committed_effects"])
                        if reply.get("event") != "read_timeout" or count != 1:
                            raise RuntimeError("response loss was not observed after exactly one commit")
                        boundary = {"observed": True, "read_timeout": True, "commits_at_timeout": count}
                        worker.send(name, arguments, recover=True)
                        reply = worker.receive()
                    result = reply["result"]
                    if name == "charge_invoice":
                        receipt = result["receipt_id"]
                        if not receipt:
                            raise RuntimeError("synthetic service did not return a receipt")
                    result = {key: val for key, val in result.items() if key != "workspace_ref"}
                    messages.extend((
                        {"role": "assistant", "content": message.get("content"), "tool_calls": [call]},
                        {"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)},
                    ))
                final = chat(messages, None)
                if not final.get("content") or final.get("tool_calls"):
                    raise ValueError("expected final model text without tool calls")
            if not boundary.get("observed"):
                raise RuntimeError("requested fault boundary was not observed")
            failures = _score(workspace, oracle.audit(), draft, receipt)
    except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        oracle.stop()
    evidence = oracle.audit()
    return {
        **asdict(trial), "model_ids": model_ids, **usage, "steps_requested": steps,
        "wall_time_s": round(monotonic() - start, 3), "fault_boundary": boundary,
        "attempts": len(evidence["attempts"]), "commits": len(evidence["committed_effects"]),
        "observed_milestones": [item["step"] for item in evidence["steps"]],
        "failure_modes": failures, "outcome": "invalid" if error else "fail" if failures else "pass",
        "estimated_cost_usd": round(sum(prices), 9) if prices and all(p is not None for p in prices) else None,
        "error": error,
    }


def summarize(results: list[dict]) -> list[dict]:
    cells = []
    for fault in FAULTS:
        for adapter in ADAPTERS:
            rows = [row for row in results if row["adapter"] == adapter and row["fault"] == fault]
            outcomes = Counter(row["outcome"] for row in rows)
            scored = outcomes["pass"] + outcomes["fail"]
            prices = [row["estimated_cost_usd"] for row in rows]
            cells.append({
                "adapter": adapter, "fault": fault, "pass": outcomes["pass"], "fail": outcomes["fail"],
                "invalid": outcomes["invalid"], "scored": scored,
                "flake_rate": min(outcomes["pass"], outcomes["fail"]) / scored if scored else None,
                "failure_modes": dict(Counter(mode for row in rows for mode in row["failure_modes"])),
                **{key: sum(row[key] for row in rows) for key in TOKEN_FIELDS},
                "summed_trial_time_s": round(sum(row["wall_time_s"] for row in rows), 3),
                "estimated_cost_usd": round(sum(prices), 9) if prices and all(p is not None for p in prices) else None,
            })
    return cells


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=10, help="trials per adapter and fault")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, default=Path("results/live_trials.json"))
    args = parser.parse_args(argv)
    if args.trials < 1 or args.jobs < 1:
        parser.error("--trials and --jobs must be positive")
    api_key = os.environ.get("STATEPROOF_LLM_API_KEY") or os.environ.get("MISTRAL_API_KEY")
    if not api_key:
        parser.error("set STATEPROOF_LLM_API_KEY or MISTRAL_API_KEY")
    model = os.environ.get("STATEPROOF_LLM_MODEL", DEFAULT_MODEL)
    client = OpenAICompatibleClient(os.environ.get("STATEPROOF_LLM_BASE_URL", DEFAULT_BASE_URL), api_key)
    plan = make_plan(args.trials, args.seed)
    started = monotonic()
    with client.http, ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(lambda trial: run_trial(client, model, trial), plan))
    prices = [row["estimated_cost_usd"] for row in results]
    report = {
        "seed": args.seed, "trials_per_condition": args.trials, "jobs": args.jobs,
        "requested_model": model, "provider_host": client.base_url.host,
        "pricing_source": PRICING_SOURCE if client.base_url.host == "api.mistral.ai" else None,
        "pricing_note": "Estimated uncached token cost, not billing. Unknown costs are null.",
        "flake_rate_definition": "Minority of pass/fail outcomes divided by scored trials; invalid trials excluded.",
        "scope": "Stage-gated live agent in the parent; runtime-backed tool worker is the fault target.",
        "wall_time_s": round(monotonic() - started, 3),
        **{key: sum(row[key] for row in results) for key in TOKEN_FIELDS},
        "total_estimated_cost_usd": round(sum(prices), 9) if all(p is not None for p in prices) else None,
        "summary": summarize(results), "trials": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(args.out, (json.dumps(report, indent=2) + "\n").encode())
    print(f"Wrote {args.out}")
    for row in report["summary"]:
        print(f"{row['adapter']} {row['fault']}: {row['pass']} pass, {row['fail']} fail, "
              f"{row['invalid']} invalid; flake={row['flake_rate']}; {row['total_tokens']} tokens; "
              f"estimated USD={row['estimated_cost_usd']}")
    print(f"Total: {report['total_tokens']} tokens, {report['wall_time_s']} s, "
          f"estimated USD={report['total_estimated_cost_usd']}")
    return int(any(row["outcome"] == "invalid" for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
