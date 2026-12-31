import shutil
from threading import Lock

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from ..spec import ScenarioOutcome, ScenarioRunContext
from ..verifier import SCENARIOS, workspace_hashes
from ._workflow import atomic_write, effect, grant, lost_receipt, parallel_resume
from .langgraph_sqlite import LangGraphDefault, _config, _pipeline, _tool_graph


class LangGraphBestPractice(LangGraphDefault):
    name = "langgraph-best-practice"
    durability = "sync"
    cache_tasks = True

    def run_s2(self, context: ScenarioRunContext) -> ScenarioOutcome:
        intent = next(iter(SCENARIOS[context.scenario_id].intents))
        key = f"{_config(context)['configurable']['thread_id']}:{intent}"
        return self.recover_s2(context, lambda: effect(context, key=key), lambda: lost_receipt(context))

    def run_s3(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace, database = self._inputs(context)
        config = _config(context)
        thread_lock = Lock()
        with SqliteSaver.from_conn_string(str(database)) as saver:
            graph = _tool_graph(context, saver, gated=True)
            result = graph.invoke({}, config, durability=self.durability)
            pending, = result["__interrupt__"]
            token = grant(context)

            def resume() -> None:
                with thread_lock:
                    state = graph.get_state(config)
                    if any(item.id == pending.id for item in state.interrupts):
                        graph.invoke(Command(resume={pending.id: token}), config, durability=self.durability)

            parallel_resume(resume)
            result = graph.get_state(config).values
        return ScenarioOutcome(reported_receipts=result.get("receipts", []), workspace_dir=workspace)

    def run_s4(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace, database = self._inputs(context)
        archive = context.workdir / "artifacts"
        config = _config(context)
        with SqliteSaver.from_conn_string(str(database)) as saver:
            graph = _pipeline(context, workspace, saver, pause=True, archive=archive)
            graph.invoke({}, config, durability=self.durability)
            if graph.get_state(config).next != ("finish",):
                raise RuntimeError("graph did not stop after the durable write")
        shutil.rmtree(workspace)
        with SqliteSaver.from_conn_string(str(database)) as saver:
            graph = _pipeline(context, workspace, saver)
            manifest = graph.get_state(config).values["manifest"]
        if not manifest or workspace_hashes(archive) != manifest:
            raise RuntimeError("durable artifacts do not match the checkpoint manifest")
        for name in manifest:
            atomic_write(workspace / name, (archive / name).read_bytes())
        return self._recover(context, workspace, database)
