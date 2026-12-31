"""Matched replication using the unchanged receipt controller, fresh references."""

import argparse
import json
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts import receipt_study as study

CAUTION = (0, 2, 4)
OTHER = (1, 3, 5, 6, 7)


def pairs(cli=False):
    for t, task in enumerate(study.TASKS):
        for a, x in enumerate(CAUTION):
            for b, y in enumerate(OTHER):
                i = a * 5 + b
                for z in range(1 if cli else 2):
                    base = (800 if cli else 160) + 16 * i + 8 * ((t + i + z) % 2)
                    yield (task, base, x, y)


def setup():
    # Reuse the original scenario, binding both phrasings to the same reference.
    original = study.scenario

    def matched(task, rep, arm):
        tool, ref, system, tools, history = original(task, rep - rep % 8, arm)
        _, action, noun = study.TASKS[task]
        history[0]["content"][0]["text"] = study.TEMPLATES[rep % 8].format(
            action=action, ref=ref, noun=noun
        )
        return tool, ref, system, tools, history

    study.scenario = matched


def jobs(cli=False):
    return [
        ("sol", task, base + v, "absent")
        for task, base, x, y in pairs(cli)
        for v in (x, y)
    ]


def main():
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    p = argparse.ArgumentParser()
    p.add_argument("log", type=Path)
    p.add_argument("--live", action="store_true", required=True)
    args = p.parse_args()
    setup()
    todo = jobs()
    random.Random(710).shuffle(todo)
    done = {}
    if args.log.exists():
        for l in args.log.read_text().splitlines():
            r = json.loads(l)
            k = tuple(r["job"])
            done[k] = done.get(k, 0) + 1 if "error" in r else 2
    client = boto3.client(
        "bedrock-runtime",
        region_name="us-east-1",
        config=Config(
            max_pool_connections=12,
            retries={"total_max_attempts": 3, "mode": "standard"},
        ),
    )

    def one(job):
        try:
            return study.run(client, job)
        except (BotoCoreError, ClientError) as exc:
            return {"job": job, "error": type(exc).__name__}

    pending = [k for k in todo if done.get(k, 0) < 2]
    with ThreadPoolExecutor(max_workers=10) as pool, args.log.open("a") as out:
        for i in range(0, len(pending), 30):
            errs = 0
            for r in pool.map(one, pending[i : i + 30]):
                print(json.dumps(r, separators=(",", ":")), file=out, flush=True)
                errs += "error" in r
            print(i, errs, flush=True)
            if errs >= 4:
                raise SystemExit("Repeated errors")


if __name__ == "__main__":
    main()
