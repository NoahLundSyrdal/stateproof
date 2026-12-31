"""Run the paired OpenCode replication or the refund stress jobs."""

import argparse
import json
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import receipt_opencode, sol_pairs


def main():
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=["pairs", "stress", "pilot"])
    p.add_argument("log", type=Path)
    p.add_argument("--workers", type=int, default=5)
    p.add_argument("--live", action="store_true", required=True)
    p.add_argument("--batch", type=int, default=50)
    args = p.parse_args()
    if not os.getenv("AWS_BEARER_TOKEN_BEDROCK"):
        p.error("Bedrock token required")
    if args.kind == "pairs":
        sol_pairs.setup()
        todo = sol_pairs.jobs(True)
        run = receipt_opencode.experiment
    else:
        from scripts.restart_refund import experiment, jobs

        todo = jobs(args.kind == "pilot")
        run = experiment
    random.Random(7415).shuffle(todo)
    done = {}
    if args.log.exists():
        for l in args.log.read_text().splitlines():
            r = json.loads(l)
            k = tuple(r["job"])
            assert k in todo
            done[k] = done.get(k, 0) + 1 if "error" in r else 2
    pending = sorted(
        [j for j in todo if done.get(j, 0) < 2], key=lambda j: done.get(j, 0)
    )
    if not pending:
        print("Complete")
        return

    def one(job):
        try:
            with TemporaryDirectory() as d:
                result = run(job, Path(d))
            return result
        except OSError:
            return {"job": job, "error": "LocalIOError"}
        except (RuntimeError, TimeoutError, ValueError) as e:
            return {"job": job, "error": type(e).__name__}

    errors = 0
    start = time.time()
    with (
        ThreadPoolExecutor(max_workers=args.workers) as pool,
        args.log.open("a") as out,
    ):
        futures = [pool.submit(one, j) for j in pending[: args.batch]]
        for i, f in enumerate(as_completed(futures)):
            if f.cancelled():
                continue
            r = f.result()
            print(json.dumps(r, separators=(",", ":")), file=out, flush=True)
            errors += "error" in r
            print(
                i + 1,
                r["job"],
                r.get("error", "ok"),
                round(time.time() - start),
                flush=True,
            )
            if errors >= 5:
                for other in futures:
                    other.cancel()
    if errors >= 5:
        raise SystemExit("Repeated technical failures")
    if errors or len(pending) > args.batch:
        raise SystemExit(10)


if __name__ == "__main__":
    main()
