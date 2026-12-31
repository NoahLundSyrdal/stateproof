import os
import shutil
import signal
import subprocess
from pathlib import Path

from ..durable_workspace import agentlinux_binary
from ..spec import ScenarioOutcome, ScenarioRunContext
from ..verifier import SCENARIOS
from ._workflow import DEADLINE, atomic_write, observe
from .process_baseline import ProcessBaseline


_POLICY = b"""
[agent]
name = "stateproof"
goal = "exercise interrupted workspace writes"
[fs]
read = ["/usr", "/lib", "/lib64", "/bin", "/etc", "/proc", "/dev/null", "/dev/urandom", "$WORKSPACE"]
write = ["$WORKSPACE", "/dev/null"]
deny = []
[net]
connect_tcp = []
bind_tcp = []
[exec]
approve = []
deny = []
default = "allow"
[budget]
wall_seconds = 15
cpu_seconds = 5
memory_mb = 128
max_procs = 16
max_file_mb = 1
[workspace]
path = "."
mode = "overlay"
"""


class AgentLinux(ProcessBaseline):
    name = "agent-linux"
    version = "0.1.0"

    def _invoke(self, context: ScenarioRunContext, *args: str, cwd=None, expected=0) -> str:
        binary = agentlinux_binary()
        if not binary:
            raise NotImplementedError("agentlinux binary not found; set AGENTLINUX_BIN")
        home = context.workdir / "agent-home"
        home.mkdir(exist_ok=True)
        try:
            result = subprocess.run(
                [binary, *args], cwd=cwd,
                env={**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(home / "data"),
                     "XDG_STATE_HOME": str(home / "state")},
                capture_output=True, text=True, timeout=DEADLINE,
            )
        except FileNotFoundError as exc:
            raise NotImplementedError("agentlinux binary not found; set AGENTLINUX_BIN") from exc
        if result.returncode != expected:
            raise RuntimeError(f"agentlinux {args[0]} exited {result.returncode}: {result.stderr.strip()}")
        return result.stdout

    def _space(self, context: ScenarioRunContext, *args: str) -> None:
        self._invoke(context, "space", *args)

    def _initialize(self, context: ScenarioRunContext) -> Path:
        workspace = super()._initialize(context)
        self._space(context, "init", "workflow", "--from", str(workspace))
        return workspace

    def _persist(self, context: ScenarioRunContext, workspace: Path) -> None:
        self._space(context, "commit", "workflow", "main", str(workspace))

    def _restore(self, context: ScenarioRunContext, workspace: Path) -> None:
        if workspace.exists():
            shutil.rmtree(workspace)
        self._space(context, "checkout", "workflow", "main", str(workspace))

    def run_s1(self, context: ScenarioRunContext) -> ScenarioOutcome:
        workspace = self._initialize(context)
        policy = context.workdir / "offline.toml"
        atomic_write(policy, _POLICY)
        spec = SCENARIOS[context.scenario_id]
        draft = spec.files["draft.txt"]
        output = self._invoke(
            context, "run", "--policy", str(policy), "--non-interactive", "--", "/bin/sh", "-ec",
            'printf %s "$1" > draft.txt; sync -f draft.txt; echo draft-synced; kill -KILL "$$"',
            "stateproof", draft.decode(), cwd=workspace, expected=128 + signal.SIGKILL,
        )
        session = next((line.removeprefix("session: ") for line in output.splitlines()
                        if line.startswith("session: ")), None)
        if not session or "draft-synced" not in output.splitlines() or (workspace / "draft.txt").exists():
            raise RuntimeError("SIGKILL did not leave an isolated, synced draft in a sandbox session")
        observe(context, spec.steps[0])
        self._invoke(
            context, "run", "--session", session, "--non-interactive", "--", "/bin/sh", "-ec",
            'printf %s "$1" | cmp - draft.txt', "stateproof", draft.decode(), cwd=workspace,
        )
        self._invoke(context, "commit", session, cwd=workspace)
        self._persist(context, workspace)
        self._restore(context, workspace)
        if (workspace / "draft.txt").read_bytes() != draft:
            raise RuntimeError("Space checkout did not restore the committed session draft")
        return self._recover(context, workspace, "finalize")
