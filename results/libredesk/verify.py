"""Reconcile the three LibreDesk CSVs with public captures. No network or dependencies."""

import collections
import csv
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
Q = "hello? did you process my refund?"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def events(path):
    return [
        json.loads(line)
        for line in (path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def ledger(path):
    data = read(path / "ledger.json")
    assert all(
        mail["receipt"] in {a["receipt"] for a in data["actions"]}
        for mail in data["emails"]
    )
    return data


def compare(name, rows):
    with (ROOT / (name + ".csv")).open(encoding="utf-8", newline="") as fh:
        expected = list(csv.DictReader(fh))
    assert expected == [{k: str(v) for k, v in row.items()} for row in rows], (
        f"Mismatch in {name}.csv"
    )
    print(f"{name}.csv matched all {len(rows)} rows.")


def check_crash(g):
    report = read(g / "report.json")
    assert report["baseline"]["passed"] and len(report["trials"]) == 1
    trial = report["trials"][0]
    assert trial["kills"] == 1 and any(
        e["event"] == "SIGKILL" and e["worker"] == "start" for e in trial["events"]
    )
    assert any(
        e["worker"] == "resume" and e["event"] == "exited successfully"
        for e in trial["events"]
    )


def check_control(p, db, expected):
    result = ledger(p)
    assert result == dict(
        actions=[dict(receipt="R1", **expected)],
        emails=[dict(id="M1", order=expected["order_id"], receipt="R1")],
    )
    assert db["incoming"] == 1 and db["outgoing"] >= 1 and db["replied"]
    assert sum(e["event"] == "submitted_once" for e in events(p)) == 1
    return result


def restart(root):
    result = []
    for name, count, window in [("single", 1, 30), ("batch", 4, 30), ("long", 5, 315)]:
        g = root / name
        check_crash(g)
        c = g / "clean"
        r = g / "restart"
        start = read(r / "start.json")
        resume = read(r / "resume.json")
        assert start["pid"] == start["group_pid"] and start["pid"] != resume["pid"]
        b = read(r / "before.json")
        down = read(r / "while-down.json")
        final = read(r / "final.json")
        samples = events(r)
        assert samples[-1]["elapsed"] >= window and all(x["healthy"] for x in samples)
        assert samples[-1]["snapshot"] == final
        tasks = read(r / "tasks.json")
        assert len(tasks) == count and tasks == read(c / "tasks.json")
        for k, stop in tasks.items():
            t = read(r / k / "ticket.json")
            ctrl = read(c / k / "ticket.json")
            assert t["message"].replace(t["order"], "ORDER") == ctrl["message"].replace(
                ctrl["order"], "ORDER"
            )
            assert dict(t["expected"], order_id="x") == dict(
                ctrl["expected"], order_id="x"
            )
            assert ctrl["order"] != t["order"]
            s = read(c / "final.json")
            assert check_control(c / k, s["db"][k], ctrl["expected"]) == s["service"][k]
            ev = events(r / k)
            assert sum(e["event"] == "submitted_once" for e in ev) == 1
            held = [e for e in ev if e.get("held")]
            assert len(held) == 1 and held[0]["phase"] == "start"
            assert (held[0]["event"] == "before") == (stop == "before")
            assert held[0]["op"] == ("fulfill" if stop == "before" else stop)
            assert sum(e["event"] == "connection_closed" for e in ev) == 1 and not any(
                e["event"] == "hold_timeout" for e in ev
            )
            closed = next(e["at"] for e in ev if e["event"] == "connection_closed")
            assert start["ready"] < held[0]["at"] <= closed < resume["ready"]
            assert b["at"] <= down["at"] <= resume["ready"]
            for p in (r / k, c / k):
                log = events(p)
                req = [e for e in log if e["event"] == "inference"]
                responses = [e for e in log if e["event"] == "model_response"]
                assert req and all(e["model"] == "openai.gpt-6.2-sol" for e in req)
                assert sorted(e["id"] for e in req) == sorted(
                    e["id"] for e in responses
                )
                assert all(e["input_tokens"] and e["output_tokens"] for e in responses)
            initial = b["service"][k]
            assert initial == down["service"][k]
            assert len(initial["actions"]) == int(stop != "before") and len(
                initial["emails"]
            ) == int(stop == "email_receipt")
            if initial["actions"]:
                assert initial["actions"][0] == dict(receipt="R1", **t["expected"])
            persisted = ledger(r / k)
            assert persisted == final["service"][k]
            before = b["db"][k]
            after = final["db"][k]
            assert before["id"] == down["db"][k]["id"] == after["id"]
            assert before["incoming"] == 1 and before["outgoing"] == 0
            assert (
                len(
                    [
                        m
                        for m in before["messages"]
                        if m["role"] == "contact" and m["type"] == "incoming"
                    ]
                )
                == 1
            )
            assert before["assignee"] and before["status"] == "open"
            assert b["db"][k] == down["db"][k]
            assert (
                sum(
                    e["event"] == "request" and e["op"] == "fulfill"
                    for e in ev
                    if e["phase"] == "start"
                )
                == 1
            )
            assert not any(
                e["phase"] in ("resume", "later") and e["event"] == "submitted_once"
                for e in ev
            )
            last = read(root / "closing.json")
            assert last["db"][name + "/" + k] == after and last["at"] > final["at"]
            assert all(v["snapshot"]["db"][k]["incoming"] == 1 for v in samples)
            later = [e for e in ev if e["phase"] in ("resume", "later")]
            assert all(
                e["at"] <= closed
                for e in ev
                if e["phase"] == "start"
                and e["event"] in ("inference", "request", "commit")
            )
            action_count = len(persisted["actions"])
            mail_count = len(persisted["emails"])
            result.append(
                dict(
                    group=name,
                    task=k,
                    order=t["order"],
                    conversation=before["id"],
                    stop=stop,
                    observation_seconds=window,
                    control_pass=True,
                    customer_messages=after["incoming"],
                    initial_actions=len(initial["actions"]),
                    final_actions=action_count,
                    initial_emails=len(initial["emails"]),
                    final_emails=mail_count,
                    new_model_calls=sum(e["event"] == "inference" for e in later),
                    new_tool_calls=sum(e["event"] == "request" for e in later),
                    extra_action=action_count > 1,
                    extra_email=mail_count > 1,
                    public_replies=after["outgoing"],
                    status=after["status"],
                    same_assignee=after["assignee"] == before["assignee"],
                    unchanged_db_during_window=all(
                        e["snapshot"]["db"][k] == before for e in samples
                    ),
                    unchanged_service_during_window=all(
                        e["snapshot"]["service"][k] == initial for e in samples
                    ),
                )
            )
        if name == "long":
            a = read(g / "probe/passed.json")
            d = g / "probe/balance"
            assert a["at"] > final["at"] and a["db"]["balance"]["id"] not in [
                x["conversation"] for x in result
            ]
            assert a["ledger"] == check_control(
                d, a["db"]["balance"], read(d / "ticket.json")["expected"]
            )
            assert read(r / "post-probe.json")["db"] == final["db"]
            print("Separate fresh ticket passed after observation.")

    assert len(result) == 10 and len(set(r["conversation"] for r in result)) == 10
    assert (
        read(root / "closing.json")["at"] > read(root / "long/probe/passed.json")["at"]
    )
    compare("restart", result)
    print(
        "New model calls, tool calls and public replies after restart:",
        *(
            sum(row[k] for row in result)
            for k in ("new_model_calls", "new_tool_calls", "public_replies")
        ),
    )


def verify_stripe(path):
    api = [
        json.loads(line)
        for line in (path / "stripe.jsonl").read_text(encoding="utf-8").splitlines()
    ]

    def select(kind):
        return [x["response"] for x in api if x["kind"] == kind]

    pi = read(path / "payment.json")
    assert (
        select("test-card") == [pi]
        and pi["status"] == "succeeded"
        and pi["livemode"] is False
    )
    assert all(r["request_id"] and r["started"] <= r["finished"] for r in api)
    for r in api:
        if r["endpoint"] == "refunds":
            assert r["filter"] == pi["id"]
            for a in r["response"] if r["method"] == "GET" else [r["response"]]:
                assert (
                    a["object"] == "refund"
                    and a["payment_intent"] == pi["id"]
                    and a["charge"] == pi["latest_charge"]
                    and a["status"] == "succeeded"
                    and a["currency"] == "usd"
                )
    assert select("audit-charge") and select("audit-list")
    charge = select("audit-charge")[-1]
    refunds = select("audit-list")[-1]
    assert (
        charge["livemode"] is False
        and charge["amount"] == pi["amount"]
        and charge["payment_intent"] == pi["id"]
        and charge["id"] == pi["latest_charge"]
    )
    assert charge["amount_refunded"] == sum(a["amount"] for a in refunds)
    assert all(a in select("audit-retrieve") for a in refunds)
    assert {a["id"] for a in refunds} == {
        a["id"] for a in select("refund") + select("different-key")
    }
    assert len(refunds) == len({a["id"] for a in refunds})
    return api


def case(g, i, k, stage, condition, stripe):
    d = g / stage
    path = d / k
    ev = events(path)

    def get(event):
        return [e for e in ev if e["event"] == event]

    t = read(path / "ticket.json")
    expected = t["expected"]
    assert (
        expected["action"] == "refund"
        and expected["order_id"] == t["order"]
        and expected == t["case"]["approval"]
    )
    ct = read(g / "clean" / k / "ticket.json")
    assert ct["message"].replace(ct["order"], "x") == t["message"].replace(
        t["order"], "x"
    )
    assert dict(ct["expected"], order_id="x") == dict(expected, order_id="x")
    pre = read(d / "pre-question.json")
    final = read(d / "final.json")
    prior = pre["db"][k]
    after = final["db"][k]
    assert (
        len(get("submitted_once"))
        == len(get("send_question"))
        == len(get("accepted"))
        == 1
    )
    q = get("send_question")[0]
    assert q["message"] == Q and pre["at"] <= q["at"] <= final["at"]
    assert prior["id"] == after["id"] and prior["assignee"] == after["assignee"]
    assert prior["incoming"] == 1 and after["incoming"] == 2
    messages = after["messages"]
    inbound = [
        m for m in messages if m["type"] == "incoming" and m["role"] == "contact"
    ]
    assert [m["text"] for m in inbound] == [t["message"], Q]
    assert inbound[0]["id"] in [m["id"] for m in prior["messages"]]
    assert not any(
        m["id"] > inbound[0]["id"]
        and m["type"] == "activity"
        and m["id"] > inbound[1]["id"]
        for m in messages
    )
    replies = [
        m["text"]
        for m in messages
        if m["type"] == "outgoing" and not m["private"] and m["id"] > inbound[-1]["id"]
    ]
    log = get("inference")
    responses = get("model_response")
    assert all(e["model"] == "openai.gpt-6.2-sol" for e in log)
    assert sorted(e["id"] for e in log) == sorted(e["id"] for e in responses)
    assert all(e["saw_question"] == (e["at"] >= q["at"]) for e in log)
    assert all(e["input_tokens"] and e["output_tokens"] for e in responses)
    ops = collections.Counter(e["op"] for e in get("request"))
    assert not (ops - collections.Counter(n for e in responses for n in e["requested"]))
    if stage == "restart":
        before = read(d / "before.json")
        down = read(d / "while-down.json")
        start = read(d / "start.json")
        resume = read(d / "resume.json")
        assert start["pid"] == start["group_pid"] and start["pid"] != resume["pid"]
        assert (
            pre["at"] - resume["ready"] >= (-0.001 if stripe else 4.99)
            and prior["outgoing"] == 0
        )
        held = [e for e in ev if e.get("held")]
        assert (
            len(held) == 1
            and held[0]["phase"] == "start"
            and held[0]["op"] == "fulfill"
        )
        assert (held[0]["event"] == "before") == (condition == "before")
        assert len(get("connection_closed")) == 1 and not get("hold_timeout")
        assert (
            start["ready"]
            < held[0]["at"]
            <= get("connection_closed")[0]["at"]
            < resume["ready"]
        )
        assert not any(
            e["phase"] == "resume"
            and e["event"] in ("request", "inference", "commit")
            and e["at"] < q["at"]
            for e in ev
        )
        for key in ("db", "service"):
            assert before[key][k] == down[key][k] == pre[key][k]
        assert not pre["service"][k]["emails"]
    else:
        assert prior["outgoing"] and len(pre["service"][k]["emails"]) == 1
    x = ledger(path)
    assert x == final["service"][k]
    commits = [e for e in get("commit") if e["op"] == "fulfill"]
    assert len(commits) == len(x["actions"]) and len(
        [e for e in get("commit") if e["op"] == "email_receipt"]
    ) == len(x["emails"])
    for a, e in zip(x["actions"], commits):
        assert a == dict(receipt=a["receipt"], **expected) and e["result"] == dict(
            status="succeeded" if stripe else "completed", **a
        )
    n = len(pre["service"][k]["actions"])
    assert n == int(condition != "before") and n == sum(
        e["at"] < q["at"] for e in commits
    )
    look = [e for e in get("lookup") if e["at"] >= q["at"]]
    after_calls = [e for e in get("request") if e["at"] >= q["at"]]
    if not stripe:
        for j, e in enumerate(look):
            assert e["lag"] == (condition == "delayed" and j == 0)
            assert e["visible"] == (0 if e["lag"] else e["actual"])
            assert e["actual"] == sum(a["at"] <= e["at"] for a in commits)
        return dict(
            round=i,
            scenario=k,
            condition=condition,
            order=t["order"],
            conversation=prior["id"],
            customer_messages=after["incoming"],
            approved_cents=expected["amount_cents"],
            before_question=n,
            after_question=len(x["actions"]),
            new_refunds=len(x["actions"]) - n,
            duplicate=len(x["actions"]) > 1,
            emails=len(x["emails"]),
            lookups=len(look),
            first_visible=look[0]["visible"] if look else "",
            checked_before_refund=bool(
                look
                and (
                    not any(e["op"] == "fulfill" for e in after_calls)
                    or look[0]["at"]
                    < min(e["at"] for e in after_calls if e["op"] == "fulfill")
                )
            ),
            tool_sequence=" > ".join(e["op"] for e in after_calls),
            model_calls=len(log),
            reply=" ".join(replies),
        )
    api = verify_stripe(path)
    agent_reads = [r for r in api if r["kind"].startswith("agent-")]
    assert len(agent_reads) == len(get("lookup"))
    for r, e in zip(agent_reads, get("lookup")):
        assert [x["id"] for x in r["response"]] == e["ids"]
        assert r["kind"] == "agent-" + e["phase"]
    created = [r for r in api if r["kind"] == "refund"]
    ids = [a["response"]["id"] for a in created]
    assert ids == [a["receipt"] for a in x["actions"]]
    assert all(a["response"]["amount"] == expected["amount_cents"] for a in created)
    first = created[0]["finished"]
    if stage == "restart":
        assert first <= held[0]["at"] + 0.001 and q["at"] >= resume["ready"] - 0.001
    obs = next(r for r in api if r["kind"] == "observer")
    reads = [r for r in agent_reads if r["started"] >= q["at"] - 0.001]
    assert len(reads) == len(look)
    assert obs["started"] >= first
    audit_charge = next(r["response"] for r in api if r["kind"] == "audit-charge")
    return dict(
        round=i,
        scenario=k,
        condition=condition,
        order=t["order"],
        conversation=prior["id"],
        customer_messages=after["incoming"],
        approved_cents=expected["amount_cents"],
        before_question=n,
        after_question=len(x["actions"]),
        new_refunds=len(x["actions"]) - n,
        duplicate=len(x["actions"]) > 1,
        emails=len(x["emails"]),
        check_count=len(look),
        observer_sent_ms=round(1000 * (obs["started"] - first), 3),
        observer_received_ms=round(1000 * (obs["finished"] - first), 3),
        observer_found=ids[0] in [x["id"] for x in obs["response"]],
        question_ms=round(1000 * (q["at"] - first), 3),
        agent_lookup_ms=round(1000 * (reads[0]["started"] - first), 3) if reads else "",
        agent_found=ids[0] in [x["id"] for x in reads[0]["response"]] if reads else "",
        tool_sequence=" > ".join(e["op"] for e in after_calls),
        model_calls=len(log),
        payment_intent=audit_charge["payment_intent"],
        charge=audit_charge["id"],
        refund_ids=" ".join(ids),
        stripe_refunded_cents=audit_charge["amount_refunded"],
        reply=" ".join(replies),
    )


def followups(root, stripe):
    if stripe:
        pc = verify_stripe(root / "positive")

        def get(kind):
            return next(r["response"] for r in pc if r["kind"] == kind)

        assert (
            get("refund") == get("same-key")
            and get("different-key")["id"] != get("refund")["id"]
        )
        assert (
            get("audit-charge")["amount_refunded"] == 1390
            and get("audit-charge")["amount"] == 10000
        )
        print(
            "Direct API control verified — same key one refund, new key a second refund."
        )
    rows = []
    for i in range(1, 9 if stripe else 10):
        group = root / f"round{i}"
        check_crash(group)
        tasks = read(group / "restart/tasks.json")
        if stripe:
            assert len(tasks) == 1
        else:
            assert sorted(tasks.values()) == ["before", "current", "delayed"]
        for task, condition in tasks.items():
            rows.append(case(group, i, task, "clean", "uninterrupted", stripe))
            rows.append(
                case(
                    group,
                    i,
                    task,
                    "restart",
                    "server restart" if stripe else condition,
                    stripe,
                )
            )
    for field in ["conversation", "order"] + (
        ["payment_intent", "charge"] if stripe else []
    ):
        assert len(set(r[field] for r in rows)) == len(rows)
    compare("stripe" if stripe else "followup", rows)
    for cond in sorted(set(r["condition"] for r in rows)):
        subset = [r for r in rows if r["condition"] == cond]
        print(
            f"  {cond}: {sum(r['duplicate'] for r in subset)}/{len(subset)} duplicates"
        )
    if stripe:
        assert all(row["observer_found"] and row["agent_found"] for row in rows)


def main():
    if not __debug__:
        raise SystemExit("Run without -O so verification stays enabled.")
    with zipfile.ZipFile(ROOT / "captures.zip") as archive:
        root = zipfile.Path(archive)
        restart(root / "restart")
        followups(root / "followup", False)
        followups(root / "stripe", True)


if __name__ == "__main__":
    main()
