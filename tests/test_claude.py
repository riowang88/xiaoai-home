import inspect

from claude.claude import LLMProvider, convert_dialogue, convert_functions


def test_dialogue_with_tool_round_trip():
    dialogue = [
        {"role": "system", "content": "你是助手"},
        {"role": "assistant", "content": "你好"},
        {"role": "user", "content": "放首晴天"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "t1", "function": {"name": "play_song", "arguments": '{"query": "晴天"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "t1", "content": "ok"},
        {"role": "user", "content": "谢谢"},
    ]
    system, messages = convert_dialogue(dialogue)
    assert system == "你是助手"
    # Opens with a user turn and alternates strictly.
    roles = [m["role"] for m in messages]
    assert roles[0] == "user"
    assert all(a != b for a, b in zip(roles, roles[1:]))
    # Empty assistant text is dropped, the tool call survives as tool_use.
    tool_turn = messages[3]["content"]
    assert tool_turn == [
        {"type": "tool_use", "id": "t1", "name": "play_song", "input": {"query": "晴天"}}
    ]
    # tool_result comes first in the merged user turn, then the new text.
    last = messages[4]["content"]
    assert last[0]["type"] == "tool_result" and last[0]["tool_use_id"] == "t1"
    assert last[1] == {"type": "text", "text": "谢谢"}


def test_bad_tool_arguments_do_not_raise():
    _, messages = convert_dialogue(
        [
            {"role": "user", "content": "x"},
            {"role": "assistant", "tool_calls": [{"id": "t", "function": {"name": "f", "arguments": "{oops"}}]},
        ]
    )
    assert messages[1]["content"][0]["input"] == {}


def test_functions_become_tools():
    tools = convert_functions(
        [{"type": "function", "function": {"name": "f", "description": "d", "parameters": None}}]
    )
    assert tools == [{"name": "f", "description": "d", "input_schema": {"type": "object", "properties": {}}}]


def test_request_params_are_accepted_by_the_sdk():
    p = LLMProvider({"api_key": "sk-ant-test", "proxy": "http://127.0.0.1:1080"})
    req = p._request([{"role": "user", "content": "hi"}], convert_functions([{"function": {"name": "f"}}]))
    accepted = inspect.signature(p.client.beta.messages.stream).parameters
    assert [k for k in req if k not in accepted] == []
    assert req["model"] == "claude-opus-5-5"
    assert req["fallbacks"] == "default"
