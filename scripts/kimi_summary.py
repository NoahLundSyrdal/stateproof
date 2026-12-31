"""Recompute the prespecified matched comparisons without network access."""

import json
import sys
from collections import Counter
from math import comb, sqrt
from pathlib import Path


def interval(k, n):
    if not n:
        return None
    p = k / n
    z = 1.95996398454
    center = p + z * z / (2 * n)
    span = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [
        round(max(0, min(1, (center + sign * span) / (1 + z * z / n))), 5)
        for sign in (-1, 1)
    ]


def measure(rows):
    counts = Counter()
    for r in rows:
        saved = {"ticket": set(), "email": set()}
        for e in r["events"]:
            if e["action"] == "commit":
                assert e["id"] not in saved[e["kind"]]
                if saved[e["kind"]]:
                    counts["extra_" + e["phase"]] += 1
                saved[e["kind"]].add(e["id"])
            if e["action"] == "reused":
                assert e["id"] in saved[e["kind"]]
                counts["reused"] += 1
        assert r["counts"] == {k: len(v) for k, v in saved.items()}
        assert r["duplicates"] == sum(max(0, len(v) - 1) for v in saved.values())
        assert r["job_complete"] == (
            all(len(v) == 1 for v in saved.values())
            and any(e.get("linked") for e in r["events"])
        )
        counts["duplicates"] += int(r["duplicates"] > 0)
        counts["complete"] += int(r["job_complete"])
        counts["missing"] += int(bool(r["missing"]))
        counts["unlinked_only"] += int(r["passed"] and not r["job_complete"])
        counts["killed"] += int(r["killed"])
        counts["size"] += 1
    return {
        **counts,
        "duplicate_ci": interval(counts["duplicates"], len(rows)),
        "complete_ci": interval(counts["complete"], len(rows)),
    }


def compare(rows):
    result = {}
    for client in ("codex", "opencode"):
        group = {
            arm: {
                r["block"]: r for r in rows if r["agent"] == client and r["arm"] == arm
            }
            for arm in ("clean", "lost", "protected")
        }
        scores = {
            arm: measure(list(records.values())) for arm, records in group.items()
        }
        paired = group["clean"].keys() & group["lost"].keys()
        differences = [
            int(group["lost"][i]["duplicates"] > 0)
            - int(group["clean"][i]["duplicates"] > 0)
            for i in paired
        ]
        a, b = differences.count(1), differences.count(-1)
        p = min(1, 2 * sum(comb(a + b, j) for j in range(min(a, b) + 1)) / 2 ** (a + b))
        scores["paired"] = {
            "n": len(paired),
            "lost_only": a,
            "clean_only": b,
            "difference": (a - b) / len(paired) if paired else None,
            "exact_p": p,
            "bonferroni_p": min(1, 2 * p),
        }
        result[client] = scores
    return result


if __name__ == "__main__":
    print(
        json.dumps(compare(json.loads(Path(sys.argv[1]).read_text())["rows"]), indent=2)
    )
