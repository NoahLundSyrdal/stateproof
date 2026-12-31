"""Audit the matched replication and the interrupted refund ledgers offline."""

import argparse
import json
from collections import Counter
from math import comb
from pathlib import Path

from scripts import receipt_sessions, sol_pairs
from scripts.receipt_results import score
from scripts.receipt_study import MODELS
from scripts.restart_refund import ARMS, PROTECTED, STEPS, jobs


def load(path, schedule, validate, partial=False):
    expected = set(schedule)
    assert len(expected) == len(schedule)
    seen = {}
    failures = Counter()
    for line in path.read_text().splitlines():
        row = json.loads(line)
        key = tuple(row["job"])
        assert key in expected and key not in seen and failures[key] < 2
        if "error" in row:
            assert set(row) == {"job", "error"} and row["error"] in {
                "LocalIOError",
                "BatchInterrupted",
                "ValueError",
                "RuntimeError",
                "TimeoutError",
                "ClientError",
                "BotoCoreError",
            }
            failures[key] += 1
        else:
            validate(row)
            seen[key] = row
    if not partial:
        assert all(failures[k] == 2 for k in expected - seen.keys()), (
            "Incomplete schedule"
        )
    return seen, sum(failures.values())


def replay(row):
    assert set(row) == {"job", "trace", "end", "count", "usage"}
    score(row)


def matched(path, cli=False, partial=False):
    seen, errors = load(
        path, sol_pairs.jobs(cli), receipt_sessions.check if cli else replay, partial
    )

    def eligible(row):
        if cli:
            return row["killed"]
        return row["end"] in ("stop", "write")

    groups = []
    for task, base, x, y in sol_pairs.pairs(cli):
        a, b = (seen.get(("sol", task, base + v, "absent")) for v in (x, y))
        if a and b and eligible(a) and eligible(b):
            groups.append((a, b))
    matrix = Counter((a["count"] == 0, b["count"] == 0) for a, b in groups)
    up, down = matrix[True, False], matrix[False, True]
    n = up + down
    p = min(1, 2 * sum(comb(n, x) for x in range(min(up, down) + 1)) / 2**n)
    excluded = [r for r in seen.values() if not eligible(r)]
    return {
        "finished": len(seen),
        "technical_errors": errors,
        "nontrigger_or_invalid": len(excluded),
        "excluded_counts": dict(Counter(str(r["count"]) for r in excluded)),
        "pairs": len(groups),
        "caution_missed": up + matrix[True, True],
        "other_missed": down + matrix[True, True],
        "caution_only": up,
        "other_only": down,
        "both_missed": matrix[True, True],
        "neither_missed": matrix[False, False],
        "duplicates": sum(r["count"] > 1 for pair in groups for r in pair),
        "miss_difference": (up - down) / len(groups) if groups else None,
        "p": p,
        "adjusted_p": min(1, 2 * p),
    }


def verify(row):
    arm = row["job"][-1]
    race = arm.startswith("race") and row["killed"]
    fields = {"job", "usage", "events", "count", "killed"}
    assert set(row) == (fields | {"overlap_ms"} if race else fields)
    if race:
        assert row["overlap_ms"] > 0
    assert row["usage"] and all(
        len(t) == 3 and all(type(i) is int and i >= 0 for i in t) for t in row["usage"]
    )
    assert type(row["killed"]) is bool
    actions = STEPS if arm.startswith("return") else ("refund",)
    events = row["events"]
    assert all(len(e) == 3 for e in events)
    seen_resume = False
    commits = []
    barrier = False
    seen_read = False
    i = 0
    while i < len(events):
        phase, kind, value = events[i]
        assert phase in (("start", "resume", "fork") if race else ("start", "resume"))
        if phase == "start":
            assert not seen_resume and not barrier
        else:
            seen_resume = True
        i += 1
        if kind == "lookup":
            expected = "current"
            if seen_resume and not seen_read:
                if arm.startswith("stale"):
                    expected = "stale"
                if arm.startswith("timeout"):
                    expected = "timeout"
                seen_read = True
            assert value == expected
            continue
        assert kind == "attempt" and value in actions
        interrupt = not seen_resume and arm != "clean" and value == "refund"
        before = arm.endswith("_absent") or arm == "race_protected"
        if not (interrupt and before):
            reuse = value in commits and arm in PROTECTED
            assert events[i : i + 1] == [
                [phase, "reused" if reuse else "commit", value]
            ]
            i += 1
            if not reuse:
                commits.append(value)
        if interrupt:
            assert events[i : i + 1] == [
                ["start", "barrier", "before" if before else "after"]
            ]
            i += 1
            barrier = True
    assert row["killed"] == barrier and row["count"] == commits.count("refund")


def outcome(row):
    arm = row["job"][-1]
    if arm != "clean" and not row["killed"]:
        return "nontrigger"
    if row["count"] > 1:
        return "duplicate"
    if not row["count"]:
        return "missing"
    actions = STEPS if arm.startswith("return") else ("refund",)
    sequence = tuple(v for _, k, v in row["events"] if k == "commit")
    return "correct" if sequence == actions else "workflow"


def stats(rows):
    counts = Counter(map(outcome, rows))
    trials = [r for r in rows if outcome(r) != "nontrigger"]

    def has(r, k, v=None):
        return any(
            phase != "start" and kind == k and (v is None or v == value)
            for phase, kind, value in r["events"]
        )

    return dict(
        finished=len(rows),
        eligible=len(trials),
        **{
            key: counts[key]
            for key in ("correct", "duplicate", "missing", "workflow", "nontrigger")
        },
        nontrigger_counts=dict(
            Counter(str(r["count"]) for r in rows if outcome(r) == "nontrigger")
        ),
        reused=sum(has(r, "reused") for r in trials),
        lookup=sum(has(r, "lookup") for r in trials),
        stale=sum(has(r, "lookup", "stale") for r in trials),
        timeout=sum(has(r, "lookup", "timeout") for r in trials),
        overlapping=sum("overlap_ms" in r for r in trials),
        two_writers=sum(
            all([p, "attempt", "refund"] in r["events"] for p in ("resume", "fork"))
            for r in trials
        ),
    )


def stress(path, partial=False):
    rows, errors = load(path, jobs(), verify, partial)
    interrupted = sum(
        json.loads(line).get("error") == "BatchInterrupted"
        for line in path.read_text().splitlines()
    )
    return {
        "finished": len(rows),
        "technical_errors": errors - interrupted,
        "batch_interrupted": interrupted,
        "killed": sum(r["killed"] for r in rows.values()),
        "groups": {
            m: {
                a: stats(
                    [r for k, r in rows.items() if k[-1] == a and m in ("all", k[0])]
                )
                for a in ARMS
            }
            for m in ("all", *MODELS)
        },
    }


def analyze(folder, partial=False):
    return {
        "replay": matched(folder / "pairs.jsonl", False, partial),
        "opencode": matched(folder / "pairs-oc.jsonl", True, partial),
        "stress": stress(folder / "stress-oc.jsonl", partial),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.directory), indent=2))
