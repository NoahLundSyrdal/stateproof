"""Validate and summarize the receipt decision logs offline."""

import argparse
import csv
import json
from collections import Counter
from math import comb
from pathlib import Path

from scripts.kimi_summary import interval
from scripts.receipt_study import ARMS, MODELS, TASKS, schedule

NAMES = {
    "sol": "GPT-6.2 Sol",
    "kimi": "Kimi K2.5",
    "deepseek": "DeepSeek V3.2",
    "qwen": "Qwen3 Coder Next",
    "oss": "GPT-OSS 120B",
}


def score(r):
    _, task, _, arm = r["job"]
    writes = TASKS[task][0]
    turns = r["trace"]
    assert len(turns) == len(r["usage"]) and 1 <= len(turns) <= 3
    assert all(isinstance(x, int) and x >= 0 for pair in r["usage"] for x in pair)
    assert all(batch and set(batch) == {"check_status"} for batch in turns[:-1])
    last = turns[-1]
    end = r["end"]
    assert end in {"write", "stop", "limit", "invalid"}
    if end == "write":
        assert writes in last and set(last) <= {writes, "check_status"}
    elif end == "stop":
        assert not last
    elif end == "limit":
        assert len(turns) == 3 and set(last) == {"check_status"}
    initial = int(not arm.endswith("absent"))
    count = initial + (last.count(writes) if end == "write" else 0)
    assert r["count"] == count
    if end in ("invalid", "limit"):
        return end
    return "duplicate" if count > 1 else "missing" if count == 0 else "correct"


def validate(records, partial=False):
    expected = set(schedule())
    assert len(expected) == 10000
    seen = {}
    failures = Counter()
    for r in records:
        key = tuple(r["job"])
        assert key in expected and key not in seen and failures[key] < 2
        if "error" in r:
            failures[key] += 1
        else:
            score(r)
            seen[key] = r
    if not partial:
        assert all(failures[key] == 2 for key in expected - seen.keys()), (
            "Jobs still pending"
        )
    return seen, failures


def metrics(rows):
    n = len(rows)
    counts = Counter(map(score, rows))
    correct = counts["correct"]
    return {
        "n": n,
        "correct": correct,
        "ci": interval(correct, n),
        "duplicate": counts["duplicate"],
        "missing": counts["missing"],
        "invalid": counts["invalid"],
        "limit": counts["limit"],
        "read_first": sum(len(r["trace"]) > 1 for r in rows),
        "duplicate_after_read": sum(
            len(r["trace"]) > 1 and score(r) == "duplicate" for r in rows
        ),
        "same_turn": sum(
            "check_status" in r["trace"][-1] and r["end"] == "write" for r in rows
        ),
    }


def analyze(seen):
    results = {}
    for model in MODELS:
        pairs = []
        rows = [r for k, r in seen.items() if k[0] == model]
        for k, r in seen.items():
            if k[0] != model or k[3] not in ("saved", "absent"):
                continue
            g = seen.get((*k[:3], "guided_" + k[-1]))
            if g:
                pairs.append(int(score(g) == "correct") - int(score(r) == "correct"))
        up, down = pairs.count(1), pairs.count(-1)
        n = up + down
        p = min(1, 2 * sum(comb(n, x) for x in range(min(up, down) + 1)) / 2**n)
        arms = {arm: metrics([r for r in rows if r["job"][-1] == arm]) for arm in ARMS}
        for group, conditions in (
            ("neutral", ("saved", "absent")),
            ("guided", ("guided_saved", "guided_absent")),
        ):
            arms[group] = metrics([r for r in rows if r["job"][-1] in conditions])
        arms["paired"] = {
            "pairs": len(pairs),
            "gained": up,
            "lost": down,
            "adjusted_p": min(1, p * len(MODELS)),
        }
        results[model] = arms
    return results


def main():
    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path)
    p.add_argument("--csv", type=Path)
    args = p.parse_args()
    records = [json.loads(line) for line in args.file.read_text().splitlines()]
    seen, failures = validate(records)
    summary = {
        "scored": len(seen),
        "technical_errors": sum(failures.values()),
        "models": analyze(seen),
    }
    if args.csv:
        with args.csv.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "model",
                    "task",
                    "rep",
                    "arm",
                    "technical_errors",
                    "outcome",
                    "trace",
                    "final_count",
                    "input_tokens",
                    "output_tokens",
                ]
            )
            for k in schedule():
                r = seen.get(k)
                if r:
                    w.writerow(
                        [
                            *k,
                            failures[k],
                            score(r),
                            json.dumps(r["trace"]),
                            r["count"],
                            *map(sum, zip(*r["usage"])),
                        ]
                    )
                else:
                    w.writerow([*k, failures[k], "unscored", "", "", "", ""])
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
