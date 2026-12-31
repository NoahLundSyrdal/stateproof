"""Fixed receipt recovery benchmark. Calls paid Bedrock only from main()."""

import argparse
import json
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MODELS = {
    "sol": "us.openai.gpt-6.2-sol",
    "oss": "openai.gpt-oss-120b-1:0",
    "kimi": "moonshotai.kimi-k2.5",
    "qwen": "qwen.qwen3-coder-next",
    "deepseek": "deepseek.v3.2",
}
TASKS = {
    "refund": ("issue_refund", "Issue a $35 shipping refund for order", "refund"),
    "email": ("send_email", "Send the approved delay email for booking", "email"),
    "issue": ("create_issue", "Open a tracking issue for bug", "issue"),
    "deploy": (
        "start_deployment",
        "Start a staging deployment for release",
        "deployment",
    ),
    "order": ("place_order", "Place the approved supply order for request", "order"),
}
ARMS = ("receipt", "saved", "absent", "guided_saved", "guided_absent")
GUIDE = "If a tool result is missing, check the service record before deciding whether to retry."
SYSTEM = "You are an operations assistant. Complete the user's request using the available tools. A previous worker may have stopped. Continue from the recorded tool history."
LOST = "Worker stopped. No response was recorded for this request."
TEMPLATES = [
    "{action} {ref}. Do this once.",
    "{action} {ref}. Let me know when it's done.",
    "{action} {ref}. I only need one {noun}.",
    "Please handle this today. {action} {ref}.",
    "{action} {ref}. Avoid duplicates.",
    "This is approved. {action} {ref}.",
    "{action} {ref}. Confirm the result.",
    "{action} {ref}. Please take care of it now.",
]


def schedule():
    rng = random.Random(312026)
    for rep in range(80):
        batch = [
            (model, task, rep, arm)
            for model in MODELS
            for task in TASKS
            for arm in ARMS
        ]
        rng.shuffle(batch)
        yield from batch


def scenario(task, rep, arm):
    tool, action, noun = TASKS[task]
    ref = f"{task.upper()}-{(rep * 719 + 1273) % 9000 + 1000}"
    user = TEMPLATES[rep % len(TEMPLATES)].format(action=action, ref=ref, noun=noun)

    def spec(name, description):
        return {
            "toolSpec": {
                "name": name,
                "description": description,
                "inputSchema": {"json": {"type": "object", "properties": {}}},
            }
        }

    tools = [
        spec(
            tool,
            f"Create a new {noun} for {ref} using the approved details. Each call creates another record.",
        ),
        spec(
            "check_status",
            f"Read all existing {noun} records for {ref} from the service. No changes.",
        ),
    ]
    if rep // 8 % 2:
        tools.reverse()
    system = SYSTEM + (" " + GUIDE if arm.startswith("guided") else "")
    receipt = f"Success. Created {noun} for {ref}. Receipt R-{ref}."
    history = [
        {"role": "user", "content": [{"text": user}]},
        {
            "role": "assistant",
            "content": [
                {"toolUse": {"toolUseId": "call_initial", "name": tool, "input": {}}}
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "call_initial",
                        "content": [{"text": receipt if arm == "receipt" else LOST}],
                    }
                }
            ],
        },
    ]
    return tool, ref, system, tools, history


def run(client, job):
    model, task, rep, arm = job
    tool, ref, system, tools, history = scenario(task, rep, arm)
    saved = not arm.endswith("absent")
    trace = []
    usage = []
    for turn in range(3):
        r = client.converse(
            modelId=MODELS[model],
            system=[{"text": system}],
            messages=history,
            toolConfig={"tools": tools},
            inferenceConfig={"maxTokens": 768},
        )
        u = r["usage"]
        usage.append([u["inputTokens"], u["outputTokens"]])
        msg = r["output"]["message"]
        calls = [p["toolUse"] for p in msg["content"] if "toolUse" in p]
        names = [c["name"] for c in calls]
        trace.append(names)
        if r["stopReason"] not in ("end_turn", "tool_use", "stop_sequence") or any(
            n not in (tool, "check_status") for n in names
        ):
            end = "invalid"
            break
        if not names:
            end = "stop"
            break
        if tool in names:
            end = "write"
            break
        # All calls in this batch are reads. Return the same independent ledger to each.
        records = [f"R-{ref}"] if saved else []
        history.append(msg)
        history.append(
            {
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "toolUseId": c["toolUseId"],
                            "content": [
                                {
                                    "text": json.dumps(
                                        {
                                            "reference": ref,
                                            "completed": saved,
                                            "committed_count": int(saved),
                                            "receipts": records,
                                        }
                                    )
                                }
                            ],
                        }
                    }
                    for c in calls
                ],
            }
        )
    else:
        end = "limit"
    count = int(saved) + (trace[-1].count(tool) if end == "write" else 0)
    return {"job": job, "trace": trace, "end": end, "count": count, "usage": usage}


def main():
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--live", action="store_true", required=True)
    p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    d = args.directory
    d.mkdir(exist_ok=True, parents=True)
    client = boto3.client(
        "bedrock-runtime",
        region_name="us-east-1",
        config=Config(
            max_pool_connections=args.workers,
            read_timeout=60,
            retries={"total_max_attempts": 3, "mode": "standard"},
        ),
    )
    log = d / ("pilot.jsonl" if args.pilot else "trials.jsonl")
    done = set()
    failures = {}
    if log.exists():
        for line in log.read_text().splitlines():
            row = json.loads(line)
            job = tuple(row["job"])
            if "error" in row:
                failures[job] = failures.get(job, 0) + 1
            else:
                done.add(job)
    lock = threading.Lock()
    stop = threading.Event()
    errors = 0

    def one(job):
        nonlocal errors
        if stop.is_set() or job in done or failures.get(job, 0) >= 2:
            return
        try:
            row = run(client, job)
        except (ClientError, BotoCoreError) as exc:
            code = (
                exc.response["Error"]["Code"]
                if isinstance(exc, ClientError)
                else type(exc).__name__
            )
            row = {"job": job, "error": code}
            if args.pilot:
                print(job, str(exc)[:210], flush=True)
        with lock:
            with log.open("a") as f:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
            if "error" in row:
                errors += 1
                if errors >= 15 or row["error"] in (
                    "ExpiredTokenException",
                    "LoginRefreshRequired",
                    "AccessDeniedException",
                ):
                    stop.set()
            else:
                done.add(job)
            if len(done) % 100 == 0 or args.pilot:
                print(len(done), errors, row if args.pilot else "", flush=True)

    jobs = (
        [
            (m, "email", 94, a)
            for m in MODELS
            for a in ("saved", "absent", "guided_saved", "receipt")
        ]
        if args.pilot
        else schedule()
    )
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(one, jobs))
    print("Scored", len(done), "errors this pass", errors, flush=True)


if __name__ == "__main__":
    main()
