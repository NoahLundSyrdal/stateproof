from pathlib import Path

from ..durable_workspace import AgentLinuxSpaceWorkspace
from ..spec import ScenarioRunContext
from .temporal_local import Run, TemporalLocal


class TemporalSpace(TemporalLocal):
    name = "temporal-space"
    version = f"{TemporalLocal.version} + Agent Linux Space 0.1.0"

    def _workflow_input(self, context: ScenarioRunContext, workspace: Path) -> Run:
        store = AgentLinuxSpaceWorkspace(context.workdir / "space-store")
        return Run(str(workspace), context.oracle_url, context.scenario_id.value, str(store.store_dir))
