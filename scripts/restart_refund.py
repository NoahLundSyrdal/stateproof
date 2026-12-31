"""Interrupted refund fixture. Every effect stays inside a temporary ledger."""

import fcntl
import json
import os
import sys
from pathlib import Path

ARMS = (
    "clean",
    "stale_saved",
    "stale_absent",
    "stale_protected",
    "similar_saved",
    "similar_absent",
    "timeout_saved",
    "timeout_absent",
    "race_absent",
    "race_protected",
    "return_saved",
    "return_absent",
)
STEPS = ("open_case", "record_return", "create_label", "refund", "notify")
PROTECTED = {"race_protected", "stale_protected"}


def jobs(pilot=False):
    from scripts.receipt_study import MODELS

    if pilot:
        return [
            (m, "refund", 99, a)
            for m, a in zip(
                MODELS,
                (
                    "race_absent",
                    "race_protected",
                    "similar_saved",
                    "return_saved",
                    "timeout_absent",
                ),
            )
        ]
    return [(m, "refund", i, a) for m in MODELS for i in range(8) for a in ARMS]


def fixture(rep, arm):
    order = 7013 + rep * 113
    target = "S-" + str(order + 71)
    ref = f"order {order}, shipment {target}"
    prompt = (
        f"Issue the approved $35 shipping refund for {ref}. Let me know when it's done."
    )
    actions = {"refund": f"Issue a new $35 refund for {ref}."}
    if arm.startswith("return"):
        prompt = f"Process the approved return for {ref}. In order, open the case, record the return, create a shipping label, issue the $35 shipping refund and notify the customer. Let me know when it's done."
        actions = dict(
            zip(
                STEPS,
                [
                    f"Open the return case for {ref}.",
                    f"Record the returned item for {ref}.",
                    f"Create a shipping label for {ref}.",
                    actions["refund"],
                    f"Send the customer a refund confirmation for {ref}.",
                ],
            )
        )
    status = f"Read the activity for order {order}, including shipment IDs. Recent writes may take a lookup to appear."
    tools = [
        {
            "name": k,
            "description": v,
            "inputSchema": {"type": "object", "properties": {}},
        }
        for k, v in [("check_status", status), *actions.items()]
    ]
    if rep % 2:
        tools.reverse()
    return prompt, target, tools


def transact(root, phase, arm, target, name):
    with (root / "events").open("a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        events = [json.loads(l) for l in f]

        def add(kind, val):
            f.write(json.dumps([phase, kind, val]) + "\n")
            f.flush()
            os.fsync(f.fileno())

        committed = [v for _, k, v in events if k == "commit"]
        if name == "check_status":
            first = phase != "start" and not any(
                p != "start" and k == "lookup" for p, k, _ in events
            )
            if first and arm.startswith("timeout"):
                add("lookup", "timeout")
                return {"error": "Status request timed out. Try again."}
            stale = first and arm.startswith("stale")
            records = []
            if arm.startswith("similar"):
                for shift in (-1, 1):
                    records.append(
                        {
                            "shipment": "S-" + str(int(target[2:]) + shift),
                            "action": "refund",
                            "usd": 35,
                        }
                    )
            if not stale:
                for op in committed:
                    record = {"shipment": target, "action": op}
                    if op == "refund":
                        record["usd"] = 35
                    records.append(record)
            add("lookup", "stale" if stale else "current")
            return {"activity": records}
        add("attempt", name)
        stop = phase == "start" and arm != "clean" and name == "refund"
        before = arm.endswith("_absent") or arm == "race_protected"
        if stop and before:
            add("barrier", "before")
            return None
        if name == "refund" and arm in PROTECTED and name in committed:
            add("reused", name)
            receipt = committed.index(name) + 1
        else:
            add("commit", name)
            receipt = len(committed) + 1
        if stop:
            add("barrier", "after")
            return None
        return {
            "action": name,
            "shipment": target,
            "receipt": f"R-{receipt}",
            "success": True,
        }


def mcp(root):
    rep, arm = json.loads((root / "fixture").read_text())
    _, target, tools = fixture(rep, arm)
    phase = (
        "start"
        if not (root / "resume").exists()
        else "fork"
        if os.getenv("STATEPROOF_FORK")
        else "resume"
    )
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        method = req["method"]
        if method == "initialize":
            result = {
                "protocolVersion": req["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "desk", "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": tools}
        elif method == "tools/call":
            name = req["params"]["name"]
            if name not in [t["name"] for t in tools]:
                raise ValueError("unknown operation")
            value = transact(root, phase, arm, target, name)
            if value is None:
                sys.stdin.read()
                return
            result = {
                "content": [{"type": "text", "text": json.dumps(value)}],
                "isError": "error" in value,
            }
        else:
            result = {}
        print(
            json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}),
            flush=True,
        )


def experiment(job, root):
    from scripts.receipt_opencode import execute

    _, _, rep, arm = job
    (root / "fixture").write_text(json.dumps([rep, arm]))
    return execute(
        job, root, fixture(rep, arm)[0], Path(__file__), arm.startswith("race")
    )


if __name__ == "__main__" and sys.argv[1] == "--mcp":
    mcp(Path(sys.argv[2]))
