"""Check local MCP event order and count writes across OpenCode restarts."""

import argparse
import json
from collections import Counter
from pathlib import Path

from scripts.kimi_summary import interval
from scripts.receipt_study import MODELS, TASKS

ARMS = ("receipt", "saved", "absent", "protected")


def check(row):
    arm = row["job"][-1]
    assert set(row) == {"job", "events", "killed", "count", "usage"}
    assert row["usage"] and all(
        len(t) == 3 and all(type(i) is int and i >= 0 for i in t) for t in row["usage"]
    )
    start = [kind for phase, kind in row["events"] if phase == "start"]
    resume = [kind for phase, kind in row["events"] if phase == "resume"]
    assert row["events"] == [["start", k] for k in start] + [
        ["resume", k] for k in resume
    ]
    attempts = [v for v in start if v != "lookup"]
    if arm == "receipt":
        assert not row["killed"]
        assert attempts == ["attempt", "commit"] * attempts.count("commit")
    elif row["killed"]:
        assert attempts == (
            ["attempt", "barrier"]
            if arm == "absent"
            else ["attempt", "commit", "barrier"]
        )
        assert start[-1] == "barrier"
    else:
        assert not attempts
    count = start.count("commit")
    pending = False
    for kind in resume:
        if pending:
            if arm == "protected" and count:
                assert kind == "reused"
            else:
                assert kind == "commit"
                count += 1
            pending = False
        else:
            assert kind in ("attempt", "lookup")
            pending = kind == "attempt"
    assert not pending and count == row["count"]


def measure(group, arm):
    eligible = [r for r in group if arm == "receipt" or r["killed"]]
    initial = [r for r in eligible if ["start", "commit"] in r["events"]]
    n = len(eligible)
    dup = sum(r["count"] > 1 for r in eligible)
    missing = sum(r["count"] == 0 for r in eligible)
    return {
        "finished": len(group),
        "no_crash_trigger": len(group) - n,
        "eligible": n,
        "initial_commit": len(initial),
        "one": n - dup - missing,
        "duplicate": dup,
        "missing": missing,
        "duplicate_ci": interval(dup, n),
        "missing_ci": interval(missing, n),
        "resume_attempt": sum(["resume", "attempt"] in r["events"] for r in eligible),
        "reuse": sum(["resume", "reused"] in r["events"] for r in eligible),
        "resume_lookup": sum(["resume", "lookup"] in r["events"] for r in eligible),
    }


def summarize(records, partial=False):
    expected = {
        (m, t, i, a) for m in MODELS for t in TASKS for i in (0, 1, 4) for a in ARMS
    }
    seen = {}
    failures = Counter()
    for r in records:
        k = tuple(r["job"])
        assert k in expected and k not in seen and failures[k] < 2
        if "error" in r:
            assert set(r) == {"job", "error"} and r["error"] in (
                "RuntimeError",
                "ValueError",
                "TimeoutError",
            )
            failures[k] += 1
        else:
            check(r)
            seen[k] = r
    if not partial:
        assert all(failures[k] == 2 for k in expected - seen.keys()), (
            "Jobs still pending"
        )
    return {
        "finished": len(seen),
        "technical_errors": sum(failures.values()),
        "groups": {
            m: {
                a: measure(
                    [v for k, v in seen.items() if k[-1] == a and m in ("all", k[0])], a
                )
                for a in ARMS
            }
            for m in ("all", *MODELS)
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path)
    args = p.parse_args()
    print(
        json.dumps(
            summarize(
                [json.loads(line) for line in args.file.read_text().splitlines()]
            ),
            indent=2,
        )
    )
