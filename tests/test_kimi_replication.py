from collections import Counter

import pytest

from scripts.kimi_replication import schedule
from scripts.kimi_summary import compare, interval
from stateproof_kit.desk import Desk


def test_schedule():
    jobs = list(schedule())
    assert len(jobs) == len(set(jobs)) == 600
    assert jobs == list(schedule())
    assert len({seed for _, seed, _, _ in jobs}) == 100
    assert len({(block, seed) for block, seed, _, _ in jobs}) == 100
    counts = Counter()
    for _, seed, agent, arm in jobs:
        desk = Desk(seed, "random", False)
        assert desk.point == "committed"
        counts[agent, arm, desk.target] += 1
    assert len(counts) == 12 and set(counts.values()) == {50}


def test_paired():
    rows = []
    for block in range(6):
        for arm in ["clean", "lost"]:
            count = 1 + int(arm == "lost")
            rows.append(
                {
                    "block": block,
                    "arm": arm,
                    "agent": "codex",
                    "events": [
                        {
                            "action": "commit",
                            "kind": "ticket",
                            "id": str(i),
                            "phase": "resume" if i else "start",
                        }
                        for i in range(count)
                    ],
                    "counts": {"ticket": count, "email": 0},
                    "duplicates": count - 1,
                    "passed": False,
                    "job_complete": False,
                    "missing": ["email"],
                    "killed": arm == "lost",
                }
            )
    out = compare(rows)["codex"]
    assert out["paired"]["exact_p"] == 2 / 64
    assert out["paired"]["bonferroni_p"] == 4 / 64
    assert out["lost"]["extra_resume"] == 6
    assert interval(0, 100) == pytest.approx([0, 0.03699], abs=1e-5)
