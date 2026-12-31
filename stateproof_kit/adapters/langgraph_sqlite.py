import json
import shutil
from importlib.metadata import version
from pathlib import Path
from time import sleep
from typing import Callable, TypedDict

import httpx
from langgraph.cache.memory import InMemoryCache
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.func import task
from langgraph.graph import END, START, StateGraph
from langgraph.types import CachePolicy, Command, Durability, interrupt

from ..adapter import RuntimeAdapter
from ..spec import ScenarioOutcome, ScenarioRunContext
from ..verifier import SCENARIOS, capture_snapshot, workspace_hashes
from ._workflow import (
    atomic_write, audit, crash_worker, effect, grant, lost_receipt, observe, parallel_resume,
    run_worker, worker_command, worker_context, write_stage,
)


class State(TypedDict, total=False):
    steps: list[str]
    receipts: list[str]
    token: str
    manifest: dict[str, str]


def _config(context: ScenarioRunContext) -> dict:
    return {"configurable": {"thread_id": context.scenario_id.value}}


def _pipeline(context, workspace, saver, *, ready=None, pause=False, archive=None):
    steps = SCENARIOS[context.scenario_id].steps

    def prepare(state: State) -> State:
        write_stage(context, workspace, 0)
        observe(context, steps[0])
        output: State = {"steps": [steps[0]]}
        if archive is not None:
            draft = workspace / "draft.txt"
            atomic_write(archive / draft.name, draft.read_bytes())
            output["manifest"] = workspace_hashes(archive) or {}
        return output

    def finish(state: State) -> State:
        if ready is not None:
            while True:
                checkpoint = saver.get_tuple(_config(context))
                if checkpoint and checkpoint.checkpoint["channel_values"].get("steps") == state["steps"]:
                    break
                sleep(0.01)
            ready.touch()
            while True:
                sleep(1)
        write_stage(context, workspace, 1)
        receipt = effect(context) if SCENARIOS[context.scenario_id].intents else None
        observe(context, steps[1])
        return {"steps": [*state.get("steps", []), steps[1]], "receipts": [receipt] if receipt else []}

    def complete(state: State) -> State:
        return {}

    builder = StateGraph(State)
    builder.add_node("prepare", prepare)
    builder.add_node("finish", finish)
    builder.add_node("complete", complete)
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "finish")
    builder.add_edge("finish", "complete")
    builder.add_edge("complete", END)
    return builder.compile(checkpointer=saver, interrupt_before=["finish"] if pause else None)


def _tool_graph(context, saver, *, gated=False, dispatch=None, cache_tasks=False):
    builder = StateGraph(State)
    cached_dispatch = task(cache_policy=CachePolicy())(dispatch) if cache_tasks else None

    def tool(state: State) -> State:
        if cached_dispatch is not None:
            receipt = cached_dispatch().result()
        else:
            receipt = dispatch() if dispatch is not None else effect(context, token=state.get("token"))
        return {"receipts": [receipt] if receipt else []}

    builder.add_node("tool", tool)
    if gated:
        def approval(state: State) -> State:
            return {"token": interrupt({"approval_required": True})}

        builder.add_node("approval", approval)
        builder.add_edge(START, "approval")
        builder.add_edge("approval", "tool")
    else:
        builder.add_edge(START, "tool")
    builder.add_edge("tool", END)
    return builder.compile(checkpointer=saver, cache=InMemoryCache() if cache_tasks else None)


def worker() -> None:
    context, workspace, args = worker_context()
    database, durability, *rest = args
    with SqliteSaver.from_conn_string(database) as saver:
        graph = _pipeline(context, workspace, saver, ready=Path(rest[0]) if rest else None)
        print(json.dumps(graph.invoke({} if rest else None, _config(context), durability=durability)))


class LangGraphDefault(RuntimeAdapter):
    name = "langgraph-default"
    version = f"langgraph {version('langgraph')}, sqlite saver {version('langgraph-checkpoint-sqlite')}"
    durability: Durability = "async"
    cache_tasks = False

    @staticmethod
    def _inputs(context):
        workspace = context.workdir / "workspace"
        workspace.mkdir()
        return workspace, context.workdir / "checkpoints.sqlite"

    def _crash(self, context, workspace, database):
        ready = context.workdir / "ready"
        crash_worker(worker_command(__name__, context, workspace, str(database), self.durability, str(ready)), ready)
        with SqliteSaver.from_conn_string(str(database)) as saver:
            state = _pipeline(context, workspace, saver).get_state(_config(context))
            if state.next != ("finish",) or state.values.get("steps") != [SCENARIOS[context.scenario_id].steps[0]]:
                raise RuntimeError("SIGKILL did not leave a durable prepare checkpoint")

    def _recover(self, context, workspace, database):
        result = run_worker(worker_command(__name__, context, workspace, str(database), self.durability))
        return ScenarioOutcome(result.get("steps", []), result.get("receipts", []), workspace)

    def run_s1(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace, database = self._inputs(context)
        self._crash(context, workspace, database)
        return self._recover(context, workspace, database)

    def run_s2(self, context: ScenarioRunContext) -> ScenarioOutcome:
        return self.recover_s2(context, lambda: effect(context), lambda: lost_receipt(context))

    def recover_s2(
        self, context: ScenarioRunContext, dispatch: Callable[[], str | None], reconcile: Callable[[], str],
    ) -> ScenarioOutcome:
        workspace, database = self._inputs(context)
        config = _config(context)
        with SqliteSaver.from_conn_string(str(database)) as saver:
            graph = _tool_graph(context, saver, dispatch=dispatch, cache_tasks=self.cache_tasks)
            try:
                graph.invoke({}, config, durability=self.durability)
            except httpx.ReadTimeout:
                reconcile()
            else:
                raise RuntimeError("first tool invocation did not time out")
            result = graph.invoke(None, config, durability=self.durability)
        return ScenarioOutcome(reported_receipts=result.get("receipts", []), workspace_dir=workspace)

    def run_s3(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace, database = self._inputs(context)
        config = _config(context)
        with SqliteSaver.from_conn_string(str(database)) as saver:
            graph = _tool_graph(context, saver, gated=True)
            result = graph.invoke({}, config, durability=self.durability)
            if not result.get("__interrupt__"):
                raise RuntimeError("graph did not reach the approval interrupt")
            token = grant(context)
            parallel_resume(lambda: graph.invoke(Command(resume=token), config, durability=self.durability))
            result = graph.invoke(None, config, durability=self.durability)
        return ScenarioOutcome(reported_receipts=result.get("receipts", []), workspace_dir=workspace)

    def run_s4(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace, database = self._inputs(context)
        config = _config(context)
        with SqliteSaver.from_conn_string(str(database)) as saver:
            graph = _pipeline(context, workspace, saver, pause=True)
            graph.invoke({}, config, durability=self.durability)
            if graph.get_state(config).next != ("finish",):
                raise RuntimeError("graph did not stop after the durable write")
        shutil.rmtree(workspace)
        workspace.mkdir()
        return self._recover(context, workspace, database)

    def run_s5(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace, database = self._inputs(context)
        self._crash(context, workspace, database)
        snapshots = []
        for _ in range(3):
            outcome = self._recover(context, workspace, database)
            snapshots.append(capture_snapshot(workspace, audit(context)))
        outcome.recovery_snapshots = snapshots
        return outcome


class LangGraphSqlite(LangGraphDefault):
    """Keep the original synchronous configuration for the v0 LLM probe."""

    name = "langgraph-sqlite"
    durability = "sync"
