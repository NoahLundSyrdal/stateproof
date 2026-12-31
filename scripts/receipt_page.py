"""Compile the interactive, offline study page from the public records."""

import argparse
import json
from pathlib import Path

from scripts.receipt_results import NAMES, validate
from scripts.receipt_sessions import summarize
from scripts.receipt_study import GUIDE, LOST, MODELS, TASKS, TEMPLATES, scenario


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sessions", type=Path, required=True)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    rows, _ = validate(
        [json.loads(l) for l in args.data.read_text().splitlines()], args.preview
    )
    records = [json.loads(line) for line in args.sessions.read_text().splitlines()]
    sessions = summarize(records, args.preview)
    traces = []
    for (model, task, rep, arm), row in sorted(rows.items()):
        turns = [
            "+".join(
                "R"
                if name == "check_status"
                else "W"
                if name == TASKS[task][0]
                else "?"
                for name in calls
            )
            or "-"
            for calls in row["trace"]
        ]
        traces.append(
            [model, task, rep, arm, " ".join(turns), row["end"], row["count"]]
        )
    obj = {
        "names": NAMES,
        "sessions": sessions,
        "jobs": [
            [r["job"], r["killed"], r["events"], r["count"]]
            for r in records
            if "error" not in r
        ],
        "models": MODELS,
        "tasks": TASKS,
        "templates": TEMPLATES,
        "guide": GUIDE,
        "lost": LOST,
        "traces": traces,
        "examples": {
            task: [
                scenario(task, i, "saved")[4][0]["content"][0]["text"]
                for i in range(80)
            ]
            for task in TASKS
        },
    }
    template = Path(__file__).resolve().parents[1] / "web" / "receipt.html"
    args.output.write_text(
        template.read_text().replace(
            "DATA_PLACEHOLDER",
            json.dumps(obj, separators=(",", ":")).replace("<", "\\u003c"),
        )
    )


if __name__ == "__main__":
    main()
