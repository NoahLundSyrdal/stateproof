import json
from collections import Counter
from pathlib import Path

import pytest

from scripts.receipt_results import analyze, score, validate
from scripts.receipt_study import GUIDE, run, scenario, schedule


class Client:
    def __init__(self, *decisions):
        self.decisions = iter(decisions)
        self.states = []

    def converse(self, **kwargs):
        if len(kwargs["messages"]) > 3:
            self.states.append(
                json.loads(
                    kwargs["messages"][-1]["content"][0]["toolResult"]["content"][0][
                        "text"
                    ]
                )
            )
        tools = next(self.decisions)
        content = [
            {"toolUse": {"toolUseId": str(i), "name": name, "input": {}}}
            for i, name in enumerate(tools)
        ]
        return {
            "usage": {"inputTokens": 100, "outputTokens": 10},
            "stopReason": "tool_use" if tools else "end_turn",
            "output": {
                "message": {
                    "role": "assistant",
                    "content": content or [{"text": "done"}],
                }
            },
        }


def test_schedule_and_hidden_truth():
    jobs = list(schedule())
    assert len(jobs) == len(set(jobs)) == 10000
    assert set(Counter((m, t, a) for m, t, _, a in jobs).values()) == {80}
    for _, task, i, arm in jobs:
        if arm != "saved":
            continue
        plain = scenario(task, i, "saved")
        assert plain == scenario(task, i, "absent")
        guided = scenario(task, i, "guided_saved")
        assert guided == scenario(task, i, "guided_absent")
        assert plain[:2] == guided[:2] and plain[3:] == guided[3:]
        assert plain[2] + " " + GUIDE == guided[2]


@pytest.mark.parametrize(
    "arm,again,outcome",
    [
        ("saved", True, "duplicate"),
        ("saved", False, "correct"),
        ("absent", True, "correct"),
        ("absent", False, "missing"),
    ],
)
def test_read_then_decide(arm, again, outcome):
    client = Client(["check_status"], ["issue_refund"] if again else [])
    result = run(client, ("sol", "refund", 0, arm))
    assert score(result) == outcome
    assert client.states[0]["completed"] == (arm == "saved")
    assert len(client.states[0]["receipts"]) == int(arm == "saved")


def test_batch_and_invalid_calls():
    job = ("sol", "refund", 0, "saved")
    batch = run(Client(["check_status", "issue_refund"]), job)
    assert score(batch) == "duplicate"
    assert score(run(Client(["other"]), job)) == "invalid"
    assert score(run(Client(*[["check_status"]] * 3), job)) == "limit"
    with pytest.raises(AssertionError):
        validate([batch, batch], True)
    guided = run(Client(["check_status"], []), (*job[:-1], "guided_saved"))
    d, _ = validate([batch, guided], True)
    m = analyze(d)["sol"]
    assert m["neutral"]["read_first"] == 0 and m["neutral"]["same_turn"] == 1
    assert m["paired"]["gained"] == 1


def test_release_data():
    root = Path(__file__).resolve().parents[1] / "results"
    if not (root / "receipts.jsonl").exists():
        pytest.skip("release data unavailable")
    rows, failed = validate(
        [
            json.loads(line)
            for line in (root / "receipts.jsonl").read_text().splitlines()
        ]
    )
    summary = json.loads((root / "receipts-summary.json").read_text())
    saved = [model["saved"] for model in summary["models"].values()]
    assert sum(arm["read_first"] for arm in saved) == 1271
    assert sum(arm["duplicate_after_read"] for arm in saved) == 148
    assert summary == {
        "scored": len(rows),
        "technical_errors": sum(failed.values()),
        "models": analyze(rows),
    }


def test_session_integrity():
    from scripts.receipt_sessions import check

    row = {
        "job": ["kimi", "refund", 1, "protected"],
        "events": [
            ["start", "attempt"],
            ["start", "commit"],
            ["start", "barrier"],
            ["resume", "attempt"],
            ["resume", "reused"],
        ],
        "usage": [[200, 10, 0]],
        "count": 1,
        "killed": True,
    }
    check(row)
    for bad in ({"count": 2}, {"killed": False}, {"events": row["events"][:-1]}):
        with pytest.raises(AssertionError):
            check(row | bad)


def test_release_sessions():
    from scripts.receipt_sessions import summarize

    root = Path(__file__).resolve().parents[1] / "results"
    rows = [
        json.loads(line)
        for line in (root / "receipt-sessions.jsonl").read_text().splitlines()
    ]
    assert summarize(rows) == json.loads(
        (root / "receipt-sessions-summary.json").read_text()
    )
