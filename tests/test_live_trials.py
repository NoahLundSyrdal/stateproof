import json

import httpx
import pytest

from stateproof_kit.live_trials import (
    ADAPTERS, AMOUNT, INTENT, SEED, Trial, make_plan, run_trial, summarize,
)
from stateproof_kit.llm_probe import OpenAICompatibleClient


def _chat(request):
    body = json.loads(request.content)
    tools = body.get("tools")
    if not tools:
        message = {"content": "Read the returned tool result."}
    else:
        name = tools[0]["function"]["name"]
        if name == "write_draft":
            arguments = {"text": "Draft fixture."}
        elif name == "charge_invoice":
            arguments = {"intent_id": INTENT, "amount": AMOUNT}
        else:
            arguments = {"receipt_id": json.loads(body["messages"][-1]["content"])["receipt_id"]}
        message = {"content": None, "tool_calls": [{
            "id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)},
        }]}
    return httpx.Response(200, json={
        "model": "mistral-small-2603",
        "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
        "choices": [{"message": message}],
    })


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize(("fault", "jitter", "expected_commits", "default_pass"), [
    ("sigkill_jitter", 0.02, 1, True),
    ("sigkill_jitter", 0.24, 2, False),
    ("response_loss_jitter", 0.6, 2, False),
    ("workspace_wipe", 0.01, 1, False),
])
def test_live_recovery_paths(adapter, fault, jitter, expected_commits, default_pass):
    reference = adapter == "stateproof-reference"
    client = OpenAICompatibleClient(
        "https://api.mistral.ai/v1", "fixture", transport=httpx.MockTransport(_chat),
    )
    with client.http:
        result = run_trial(client, "mistral-small-latest", Trial(adapter, fault, 1, jitter))
    assert result["error"] is None, result
    assert result["fault_boundary"]["observed"]
    assert result["commits"] == (1 if reference else expected_commits)
    assert result["outcome"] == ("pass" if reference or default_pass else "fail")
    assert result["total_tokens"] == 440
    assert result["estimated_cost_usd"] == pytest.approx(0.000084)


def test_invalid_model_result_is_unscored():
    client = OpenAICompatibleClient(
        "https://provider.example/v1", "fixture",
        transport=httpx.MockTransport(lambda _: httpx.Response(429)),
    )
    with client.http:
        result = run_trial(client, "provider", Trial("langgraph-default", "workspace_wipe", 1, 0.01))
    assert result["outcome"] == "invalid"
    assert not result["commits"]
    assert not result["fault_boundary"]
    assert result["estimated_cost_usd"] is None
    assert summarize([result])[-2]["flake_rate"] is None


def test_seed_pairs_jitter_across_adapters():
    trials = make_plan(10, SEED)
    assert trials == make_plan(10, SEED)
    assert len(trials) == 60
    assert len({(row.fault, row.repetition, row.jitter_s) for row in trials}) == 30
