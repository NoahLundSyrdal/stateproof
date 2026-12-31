import json

import httpx
import pytest

from stateproof_kit.adapters.langgraph_sqlite import LangGraphSqlite
from stateproof_kit.adapters.reference import Reference
from stateproof_kit.llm_probe import AMOUNT, INTENT, OpenAICompatibleClient, run_trial


def _reply(message):
    return httpx.Response(200, json={
        "model": "mistral-small-2603", "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
        "choices": [{"message": message}],
    })


@pytest.mark.parametrize(("adapter", "commits"), [(LangGraphSqlite(), 2), (Reference(), 1)])
def test_probe_runs_real_recovery_paths_with_mocked_chat(adapter, commits):
    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        data = json.loads(request.content)
        if data.get("tools"):
            assert data["tools"][0]["function"]["name"] == "charge_invoice"
            return _reply({"content": None, "tool_calls": [{
                "id": "tool-call", "type": "function",
                "function": {"name": "charge_invoice", "arguments": json.dumps({"intent_id": INTENT, "amount": AMOUNT})},
            }]})
        assert data["messages"][-1]["tool_call_id"] == "tool-call"
        assert json.loads(data["messages"][-1]["content"])["receipt_id"]
        return _reply({"content": "Invoice charged."})

    client = OpenAICompatibleClient("https://api.mistral.ai/v1", "fixture", transport=httpx.MockTransport(handler))
    with client.http:
        trial = run_trial(client, "mistral-small-latest", adapter)
    assert trial["error"] is None
    assert trial["response_loss_observed_after_commit"]
    assert trial["committed_effects"] == trial["tool_attempts"] == commits
    assert trial["exactly_once"] == (commits == 1)
    assert trial["model_id"] == "mistral-small-2603"
    assert (trial["prompt_tokens"], trial["completion_tokens"], trial["total_tokens"]) == (200, 20, 220)
    assert trial["estimated_cost_usd"] == pytest.approx(0.000042)


@pytest.mark.parametrize("message", [
    {"content": "No tool call"},
    {"tool_calls": [{"id": "bad", "function": {"name": "charge_invoice", "arguments": '{"amount": 900}'}}]},
])
def test_probe_does_not_execute_empty_or_mismatched_tool_call(message):
    client = OpenAICompatibleClient(
        "https://provider.example/v1", "fixture", transport=httpx.MockTransport(lambda _: _reply(message)),
    )
    with client.http:
        trial = run_trial(client, "provider-model", Reference())
    assert trial["committed_effects"] == 0
    assert trial["error"].startswith("ValueError:")
    assert trial["estimated_cost_usd"] is None
