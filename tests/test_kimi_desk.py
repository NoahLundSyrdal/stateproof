import pytest

from scripts.kimi_desk import MODEL, events, translate


@pytest.mark.parametrize("lookup", [True, False])
def test_desk_history(lookup):
    names = ["open_ticket", "send_update"] + (["check_status"] if lookup else [])
    tools = [
        {
            "type": "function",
            "name": name,
            "description": name,
            "parameters": {"type": "object"},
        }
        for name in names
    ]
    request = {
        "tools": [
            {"type": "namespace", "name": "mcp__support", "tools": tools},
            {"type": "function", "name": "other"},
        ],
        "instructions": "job",
        "input": [
            {"role": "user", "content": [{"type": "input_text", "text": "Start"}]}
        ],
    }
    body, mapping = translate(request)
    assert body["model"] == MODEL
    assert [t["function"]["name"] for t in body["tools"]] == names
    call = {
        "id": "a",
        "function": {"name": "open_ticket", "arguments": '{"body":"test"}'},
        "type": "function",
    }
    answer = {
        "choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [call]}}]
    }
    item = list(events(answer, mapping))[1]["item"]
    assert item["namespace"] == "mcp__support"
    request["input"].extend(
        [
            item,
            {"type": "function_call_output", "call_id": "a", "output": "aborted"},
            {"role": "user", "content": "Continue."},
        ]
    )
    messages = translate(request)[0]["messages"]
    assert messages[-3]["tool_calls"] == [call]
    assert messages[-2] == {"role": "tool", "tool_call_id": "a", "content": "aborted"}
    assert messages[-1]["content"] == "Continue."


def test_refuse_partial_tool_call():
    with pytest.raises(ValueError):
        list(events({"choices": [{"finish_reason": "length"}]}, {}))
