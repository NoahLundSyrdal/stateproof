"""Measure the commit-to-acknowledgment gap using a separate, local service."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import TypedDict
from urllib.parse import urlparse

import httpx

from .adapters._stage_model import decode, encode, stage_model
from .adapters._workflow import crash_worker, run_worker
from .oracle import OracleServer

INVOICE = "invoice-1042"
PAYLOAD = {"currency": "USD", "synthetic_cents": 1_000_000}
FLOWS = ("graph-resume", "graph-redeliver", "agents-redeliver")
KEYS = ("none", "runtime", "invoice")
FAULTS = ("clean", "before", "after")


class Payment(TypedDict, total=False):
    invoice: str
    receipt: str


class BarrierService(OracleServer):
    """Hold the first request on the chosen side of the actual ledger mutation."""

    def __init__(self, root, fault):
        super().__init__()
        self.root = root
        self.fault = fault
        self.release = Event()

    def barrier(self, where):
        if self.fault == where and not self.release.is_set():
            (self.root / "ready").touch()
            if not self.release.wait(60):
                raise RuntimeError("fault barrier timed out")
            return True
        return False

    def _side_effect(self, data):
        if self.barrier("before"):
            # The service abandons the in-flight operation without committing.
            return 503, {}, 0.0
        response = super()._side_effect(data)
        self.barrier("after")
        return response


def pay(url, policy, runtime_id, invoice):
    request = {"intent_id": invoice, "payload": PAYLOAD}
    if policy != "none":
        request["idempotency_key"] = runtime_id if policy == "runtime" else invoice
    result = httpx.post(url + "/side-effect", json=request, timeout=75, trust_env=False)
    result.raise_for_status()
    return result.json()["receipt_id"]


def graph(root, url, flow, policy, recovering):
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.runtime import Runtime

    def charge(state: Payment, runtime: Runtime):
        return {
            "receipt": pay(
                url, policy, runtime.execution_info.task_id, state["invoice"]
            )
        }

    builder = StateGraph(Payment)
    builder.add_node("charge", charge)
    builder.add_edge(START, "charge")
    builder.add_edge("charge", END)
    config = {"configurable": {"thread_id": "billing"}}
    with SqliteSaver.from_conn_string(str(root / "graph.sqlite")) as saver:
        app = builder.compile(checkpointer=saver)
        if recovering and "charge" not in app.get_state(config).next:
            raise RuntimeError("missing pending charge in the persisted checkpoint")
        data = None if recovering and flow == "graph-resume" else {"invoice": INVOICE}
        return app.invoke(data, config, durability="sync")["receipt"]


async def agents(root, url, policy):
    from agents import (
        Agent,
        OpenAIChatCompletionsModel,
        RunConfig,
        Runner,
        SQLiteSession,
        function_tool,
    )
    from agents.tool_context import ToolContext
    from openai import AsyncOpenAI

    @function_tool(failure_error_function=None)
    def charge(ctx: ToolContext) -> str:
        """Charge the synthetic invoice in the local test ledger."""
        return encode("charge", pay(url, policy, ctx.tool_call_id, INVOICE))

    session = SQLiteSession("billing", root / "session.sqlite")
    try:
        with stage_model("charge") as local:
            async with AsyncOpenAI(
                base_url=local + "/v1",
                api_key="fixture",
                max_retries=0,
                http_client=httpx.AsyncClient(trust_env=False),
            ) as client:
                model = OpenAIChatCompletionsModel("local-fixture", client)
                agent = Agent(name="Billing", model=model, tools=[charge])
                result = await Runner.run(
                    agent,
                    f"Pay {INVOICE}",
                    session=session,
                    max_turns=3,
                    run_config=RunConfig(tracing_disabled=True),
                )
                return decode("charge", result.final_output)
    finally:
        session.close()


def worker(root, url, flow, policy, stage):
    if urlparse(url).hostname != "127.0.0.1":
        raise ValueError("fixture requires loopback")
    if flow == "agents-redeliver":
        receipt = asyncio.run(agents(Path(root), url, policy))
    else:
        receipt = graph(Path(root), url, flow, policy, stage == "retry")
    print(json.dumps({"receipt": receipt}))


def trial(flow, policy, fault):
    if flow not in FLOWS or policy not in KEYS or fault not in FAULTS:
        raise ValueError("unknown replay configuration")
    with TemporaryDirectory(prefix="sp-invoice-") as folder:
        root = Path(folder)
        service = BarrierService(root, fault)
        command = [
            sys.executable,
            "-m",
            "stateproof_kit.replay",
            folder,
            service.start(),
            flow,
            policy,
        ]
        try:
            if fault != "clean":
                crash_worker(command + ["first"], root / "ready", timeout=45)
            pre = service.audit()
            if len(pre["committed_effects"]) != int(fault == "after"):
                raise RuntimeError("ledger did not match the requested fault point")
            service.release.set()
            response = run_worker(
                command + ["first" if fault == "clean" else "retry"], timeout=45
            )
            ledger = service.audit()
        finally:
            service.release.set()
            service.stop()

    commits = ledger["committed_effects"]
    receipts = [row["receipt_id"] for row in commits]
    keys = [row.get("idempotency_key") for row in ledger["attempts"]]
    if len(keys) != 1 + int(fault == "after") or response["receipt"] not in receipts:
        raise RuntimeError("unexpected request trace or unrecognized final receipt")
    return {
        "flow": flow,
        "key": policy,
        "fault": fault,
        "killed": fault != "clean",
        "commits_at_kill": len(pre["committed_effects"]) if fault != "clean" else None,
        "evaluated_keys": keys,
        "receipts": receipts,
        "reported": response["receipt"],
        "commits": len(receipts),
        "synthetic_cents": len(receipts) * PAYLOAD["synthetic_cents"],
    }


def run(repeats, output, full=False):
    if os.name != "posix":
        raise ValueError("the SIGKILL experiment requires a POSIX machine")
    if repeats < 1:
        raise ValueError("repeats must be positive")
    rows = []
    print("Synthetic invoice · $10,000 · loopback only", flush=True)
    flows = FLOWS if full else FLOWS[:2]
    cases = [
        (i, flow, key, fault)
        for i in range(1, repeats + 1)
        for flow in flows
        for key in KEYS
        for fault in (FAULTS if full and key == "runtime" else ("after",))
    ]

    def execute(case):
        i, flow, key, fault = case
        return dict(repeat=i, **trial(flow, key, fault))

    with ThreadPoolExecutor(max_workers=3) as pool:
        for row in pool.map(execute, cases):
            rows.append(row)
            print(
                f"{row['flow']:18} {row['key']:8} {row['fault']:6}  {row['commits']} commit(s)  "
                f"${row['synthetic_cents'] // 100:,}",
                flush=True,
            )
    if output:
        meta = {
            p: version(p)
            for p in ("langgraph", "langgraph-checkpoint-sqlite", "openai-agents")
        }
        report = {
            "versions": meta,
            "invoice": INVOICE,
            "payload": PAYLOAD,
            "rows": rows,
        }
        output.write_text(json.dumps(report, indent=2) + "\n")
    return int(
        any(
            r["commits"] != 1
            for r in rows
            if r["fault"] != "after" or r["key"] == "invoice"
        )
    )


if __name__ == "__main__":
    worker(*sys.argv[1:])
