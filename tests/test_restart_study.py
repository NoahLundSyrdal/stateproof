import json
from collections import Counter
from pathlib import Path

import pytest

from scripts.receipt_study import TASKS, scenario
from scripts.restart_refund import ARMS, STEPS, fixture, jobs, transact
from scripts.restart_results import analyze, outcome, verify
from scripts.sol_pairs import jobs as paired_jobs
from scripts.sol_pairs import pairs


def test_design():
    assert len(set(jobs())) == 480
    assert not set(jobs(True)) & set(jobs())
    for cli in (False, True):
        keys = paired_jobs(cli)
        assert len(set(keys)) == len(keys) == (150 if cli else 300)
        refs = set()
        counts = Counter()
        for task, base, x, y in pairs(cli):
            ref = scenario(task, base, "absent")[1]
            assert ref not in refs and ref not in {
                scenario(task, r, "absent")[1] for r in range(80)
            }
            refs.add(ref)
            counts[(task, x, y)] += 1
        assert len(counts) == 15 * len(TASKS)
        assert set(counts.values()) == {1 if cli else 2}


@pytest.mark.parametrize("arm", ARMS)
def test_stress_modes(tmp_path, arm):
    target = fixture(1, arm)[1]

    def call(phase, name):
        return transact(tmp_path, phase, arm, target, name)

    if arm.startswith("return"):
        for action in STEPS[:3]:
            call("start", action)
    reply = call("start", "refund")
    assert (reply is None) == (arm != "clean")
    first = call("resume", "check_status")
    second = call("resume", "check_status")
    assert ("error" in first) == arm.startswith("timeout")
    if arm.startswith("stale"):
        assert not first["activity"]
    before = arm.endswith("_absent") or arm == "race_protected"
    assert sum(
        r["shipment"] == target and r["action"] == "refund" for r in second["activity"]
    ) == int(not before)
    assert sum(r["shipment"] != target for r in second["activity"]) == (
        2 if arm.startswith("similar") else 0
    )
    if arm != "clean":
        call("resume", "refund")
    if arm.startswith("race"):
        call("fork", "refund")
    if arm.startswith("return"):
        call("resume", "notify")
    events = [json.loads(l) for l in (tmp_path / "events").read_text().splitlines()]
    duplicate = arm in {
        "stale_saved",
        "similar_saved",
        "timeout_saved",
        "race_absent",
        "return_saved",
    }
    row = {
        "job": ["sol", "refund", 1, arm],
        "killed": arm != "clean",
        "usage": [[0, 1, 0]],
        "events": events,
        "count": 1 + int(duplicate),
    }
    if arm.startswith("race"):
        row["overlap_ms"] = 30
    verify(row)
    assert outcome(row) == ("duplicate" if duplicate else "correct")
    with pytest.raises(AssertionError):
        verify(row | {"count": 9})
    with pytest.raises(AssertionError):
        verify(row | {"killed": not row["killed"]})


def test_published_summary():
    root = Path(__file__).resolve().parents[1] / "results" / "restart"
    assert analyze(root) == json.loads((root / "summary.json").read_text())
