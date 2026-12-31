"""Run the fixed schedule in docs/KIMI_PLAN.md against billed Bedrock inference."""

import argparse
import json
import random
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.live_desk import trial
from stateproof_kit.desk import Desk


def schedule():
    rng = random.Random(730146)
    seeds = {"ticket": [], "email": []}
    for seed in range(1001, 3000):
        r = random.Random(seed)
        target = r.choice(("ticket", "email"))
        if r.choice(("before", "committed")) == "committed" and len(seeds[target]) < 50:
            seeds[target].append(seed)
    order = seeds["ticket"] + seeds["email"]
    assert len(order) == 100
    rng.shuffle(order)
    for block, seed in enumerate(order, 1):
        jobs = [
            (block, seed, client, arm)
            for client in ("codex", "opencode")
            for arm in ("clean", "lost", "protected")
        ]
        rng.shuffle(jobs)
        yield from jobs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    for agent in ("codex", "opencode"):
        parser.add_argument("--" + agent, type=Path, required=True)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--batch-size", type=int, default=48)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("batch size must be positive")
    out = args.directory
    out.mkdir(parents=True, exist_ok=True)

    prior_errors = len(list(out.glob("*.err")))

    def run(job):
        block, seed, agent, arm = job
        key = f"{block:03}-{agent}-{arm}"
        path = out / (key + ".json")
        if path.exists():
            return
        for attempt in range(2):
            err = out / (key + f".{attempt}.err")
            if err.exists():
                continue
            if (
                shutil.disk_usage(out).free < 400_000_000
                or len(list(out.glob("*.err"))) > prior_errors + 6
            ):
                return
            try:
                with (
                    TemporaryDirectory() as tmp,
                    Desk(
                        seed,
                        "clean" if arm == "clean" else "random",
                        arm == "protected",
                    ) as desk,
                ):
                    row = trial(
                        getattr(args, agent).resolve(),
                        agent,
                        "mantle/moonshotai.kimi-k2.5",
                        desk,
                        Path(tmp),
                    )
            except (RuntimeError, TimeoutError, ValueError) as exc:
                err.write_text(type(exc).__name__ + " " + str(exc)[:160])
                print("ERROR", key, attempt, flush=True)
                time.sleep(4)
                continue
            row.update(block=block, arm=arm, attempt=attempt + 1)
            tmpfile = path.with_suffix(".tmp")
            tmpfile.write_text(json.dumps(row))
            tmpfile.replace(path)
            print(key, row["elapsed_ms"], row["resume_ms"], flush=True)
            return

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        pending = []
        for job in schedule():
            block, _, agent, arm = job
            name = out / f"{block:03}-{agent}-{arm}"
            if (
                not name.with_suffix(".json").exists()
                and not name.with_suffix(".1.err").exists()
            ):
                pending.append(job)
        list(pool.map(run, pending[: args.batch_size]))


if __name__ == "__main__":
    main()
