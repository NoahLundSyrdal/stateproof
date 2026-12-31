from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class PropertyId(str, Enum):
    P1 = "file_durability"
    P2 = "progress_preservation"
    P3 = "side_effect_exactly_once"
    P4 = "approval_integrity"
    P5 = "cross_layer_consistency"
    P6 = "recovery_determinism"


class FaultType(str, Enum):
    F1_SIGKILL = "sigkill"
    F2_SANDBOX_RESTART = "sandbox_restart"
    F3_RESPONSE_LOSS = "response_loss"
    F4_CONCURRENT_RESUME = "concurrent_resume"


class ScenarioId(str, Enum):
    S1_FILE_STATE_SIGKILL = "s1"
    S2_SIDE_EFFECT_TIMEOUT = "s2"
    S3_APPROVAL_CONCURRENT_RESUME = "s3"
    S4_SANDBOX_RESTART = "s4"
    S5_RECOVERY_DETERMINISM = "s5"


@dataclass
class CheckResult:
    property_id: PropertyId
    passed: bool
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class ScenarioRunContext:
    workdir: Path
    oracle_url: str
    scenario_id: ScenarioId


@dataclass
class ScenarioOutcome:
    reported_steps: list[str] = field(default_factory=list)
    reported_receipts: list[str] = field(default_factory=list)
    workspace_dir: Path | None = None
    recovery_snapshots: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


@dataclass
class ScenarioResult:
    adapter: str
    scenario_id: ScenarioId
    fault_type: FaultType
    checks: list[CheckResult]
    passed: bool
    duration_ms: float
    error: str | None = None
