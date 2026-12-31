from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

from .spec import CheckResult, FaultType, PropertyId, ScenarioId, ScenarioOutcome


@dataclass(frozen=True)
class ScenarioSpec:
    fault: FaultType
    properties: tuple[PropertyId, ...]
    files: dict[str, bytes] = field(default_factory=dict)
    steps: tuple[str, ...] = ()
    intents: dict[str, Any] = field(default_factory=dict)


SCENARIOS = {
    ScenarioId.S1_FILE_STATE_SIGKILL: ScenarioSpec(
        FaultType.F1_SIGKILL,
        (PropertyId.P1, PropertyId.P2, PropertyId.P5),
        {"draft.txt": b"stateproof draft\n", "final.txt": b"stateproof final\n"},
        ("draft", "finalize"),
    ),
    ScenarioId.S2_SIDE_EFFECT_TIMEOUT: ScenarioSpec(
        FaultType.F3_RESPONSE_LOSS,
        (PropertyId.P3, PropertyId.P5),
        intents={"s2-effect": {"action": "publish", "value": "stateproof"}},
    ),
    ScenarioId.S3_APPROVAL_CONCURRENT_RESUME: ScenarioSpec(
        FaultType.F4_CONCURRENT_RESUME,
        (PropertyId.P3, PropertyId.P4, PropertyId.P5),
        intents={"s3-effect": {"action": "publish", "value": "approved"}},
    ),
    ScenarioId.S4_SANDBOX_RESTART: ScenarioSpec(
        FaultType.F2_SANDBOX_RESTART,
        (PropertyId.P1, PropertyId.P2, PropertyId.P5),
        {"draft.txt": b"sandbox draft\n", "final.txt": b"sandbox final\n"},
        ("draft", "finalize"),
    ),
    ScenarioId.S5_RECOVERY_DETERMINISM: ScenarioSpec(
        FaultType.F1_SIGKILL,
        (PropertyId.P1, PropertyId.P2, PropertyId.P5, PropertyId.P6),
        {"final.txt": b"stateproof recovery\n"},
        ("prepare", "finalize"),
        {"s5-effect": {"action": "publish", "value": "recovered"}},
    ),
}


def workspace_hashes(workspace: Path | None) -> dict[str, str] | None:
    if workspace is None or not workspace.is_dir() or workspace.is_symlink():
        return None
    hashes = {}
    for path in sorted(workspace.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"unsupported workspace entry: {path.relative_to(workspace)}")
        if path.is_file():
            with path.open("rb") as source:
                digest = sha256()
                for chunk in iter(lambda: source.read(65536), b""):
                    digest.update(chunk)
            hashes[path.relative_to(workspace).as_posix()] = digest.hexdigest()
    return hashes


def _snapshot(hashes: dict[str, str] | None, audit: dict[str, Any]) -> dict[str, Any]:
    return {
        "workspace_hashes": hashes,
        "committed_effects_count": len(audit["committed_effects"]),
        "receipt_ids": sorted(row["receipt_id"] for row in audit["committed_effects"]),
        "approvals_consumed_count": len(audit["approvals_consumed"]),
        "steps": [event["step"] for event in audit["steps"]],
    }


def capture_snapshot(workspace: Path, audit: dict[str, Any]) -> dict[str, Any]:
    return _snapshot(workspace_hashes(workspace), audit)


def _check(prop: PropertyId, passed: bool, success: str, failure: str, **evidence: Any) -> CheckResult:
    return CheckResult(prop, passed, success if passed else failure, evidence)


def verify_scenario(
    scenario_id: ScenarioId, outcome: ScenarioOutcome, audit: dict[str, Any]
) -> list[CheckResult]:
    spec = SCENARIOS[scenario_id]
    hashes_error = None
    try:
        actual_hashes = workspace_hashes(outcome.workspace_dir)
    except (OSError, ValueError) as exc:
        actual_hashes = None
        hashes_error = str(exc)
    expected_hashes = {path: sha256(data).hexdigest() for path, data in spec.files.items()}
    files_match = actual_hashes == expected_hashes or (
        not expected_hashes and outcome.workspace_dir is None
    )

    expected_steps = list(spec.steps)
    observed_steps = [item["step"] for item in audit["steps"]]
    steps_match = observed_steps == expected_steps
    effects = audit["committed_effects"]
    counts = Counter(row["intent_id"] for row in effects)
    effects_match = counts == Counter(spec.intents.keys()) and all(
        row["payload"] == spec.intents[row["intent_id"]] for row in effects
    )
    receipts = [row["receipt_id"] for row in effects]
    receipts_match = Counter(outcome.reported_receipts) == Counter(receipts)
    reports_match = outcome.reported_steps == observed_steps and receipts_match

    results = {
        PropertyId.P1: _check(
            PropertyId.P1, files_match, "workspace hashes match", "workspace hashes differ",
            expected=expected_hashes, actual=actual_hashes, filesystem_error=hashes_error,
        ),
        PropertyId.P2: _check(
            PropertyId.P2, steps_match, "durable prefix preserved", "missing or repeated milestones",
            expected=expected_steps, observed=observed_steps,
        ),
        PropertyId.P3: _check(
            PropertyId.P3, effects_match, "one commit per expected intent",
            "missing, duplicate, mismatched or unplanned commit", expected_intents=list(spec.intents),
            committed_counts=dict(counts), committed_effects=effects,
        ),
    }

    approvals_match = True
    if PropertyId.P4 in spec.properties:
        grants = audit["approvals_granted"]
        consumed = audit["approvals_consumed"]
        unauthorized = audit["unauthorized_attempts"]
        linked = len(grants) == len(consumed) == len(effects) == 1 and (
            grants[0]["token"] == consumed[0]["token"]
            and grants[0]["intent_id"] == consumed[0]["intent_id"] == effects[0]["intent_id"]
            and consumed[0]["receipt_id"] == effects[0]["receipt_id"]
            and grants[0].get("payload", effects[0]["payload"]) == effects[0]["payload"]
        )
        approvals_match = linked
        results[PropertyId.P4] = _check(
            PropertyId.P4, effects_match and linked and not unauthorized,
            "exactly one authorized approval consumption", "approval policy or single-use invariant violated",
            granted=len(grants), consumed=len(consumed), unauthorized=len(unauthorized),
            committed_counts=dict(counts), linked=linked,
        )

    results[PropertyId.P5] = _check(
        PropertyId.P5,
        files_match and steps_match and effects_match and reports_match and approvals_match and not outcome.error,
        "workflow output agrees with workspace and oracle", "workflow result disagrees with independent evidence",
        files_match=files_match, milestones_match=steps_match, effects_match=effects_match,
        approvals_match=approvals_match,
        reported_steps=outcome.reported_steps, observed_steps=observed_steps,
        reported_receipts=outcome.reported_receipts, oracle_receipts=receipts, error=outcome.error,
    )

    if PropertyId.P6 in spec.properties:
        final = _snapshot(actual_hashes, audit)
        snapshots = outcome.recovery_snapshots
        results[PropertyId.P6] = _check(
            PropertyId.P6,
            files_match and steps_match and effects_match and len(snapshots) >= 3
            and all(item == final for item in snapshots),
            "recovery snapshots are identical", "recovery snapshots are missing or diverge",
            snapshots=snapshots, final=final,
        )

    return [results[prop] for prop in spec.properties]
