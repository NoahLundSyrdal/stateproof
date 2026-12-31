"""Build a single-file, offline refund explorer from the audited records."""

import argparse
import json
from pathlib import Path

from scripts.receipt_results import NAMES
from scripts.restart_refund import fixture
from scripts.restart_results import analyze, outcome


def build(folder, output, partial=False):
    results = analyze(folder, partial)
    sessions = []
    for line in (folder / "stress-oc.jsonl").read_text().splitlines():
        r = json.loads(line)
        if "error" in r:
            continue
        model, _, rep, arm = r["job"]
        sessions.append(
            {
                "m": model,
                "ref": rep,
                "arm": arm,
                "prompt": fixture(rep, arm)[0],
                "events": r["events"],
                "result": outcome(r),
                "amount": r["count"] * 35,
                "overlap": r.get("overlap_ms"),
            }
        )
    data = {"summary": results, "names": NAMES, "jobs": sessions}
    source = (Path(__file__).resolve().parents[1] / "web" / "refund.html").read_text()
    assert source.count("STUDY_DATA") == 1
    output.write_text(
        source.replace(
            "STUDY_DATA",
            json.dumps(data, separators=(",", ":")).replace("<", "\\u003c"),
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    build(args.folder, args.output)
