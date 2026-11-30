import asyncio
import inspect
from types import SimpleNamespace

import pytest

import agent as agent_mod
from agent import TOOLS, Agent


class FakeSpeaker:
    def __init__(self):
        self.calls = []
        self.last_url = None

    async def ask_xiaoai(self, command):
        self.calls.append(("ask", command))
        return True

    async def play_url(self, url, hosts):
        self.calls.append(("play", url))
        return True

    async def set_volume(self, v):
        self.calls.append(("volume", v))
        return True, v

    async def pause(self):
        return True

    async def stop(self):
        return True

    async def resume(self, hosts):
        return True


def text(t):
    return SimpleNamespace(type="text", text=t)


def tool(name, args, id="t1"):
    return SimpleNamespace(type="tool_use", name=name, input=args, id=id)


def resp(stop, *blocks):
    return SimpleNamespace(stop_reason=stop, content=list(blocks), stop_details=None)


@pytest.fixture()
def agent(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("MUSICNEST_URL", "http://10.0.0.5:8080")
    monkeypatch.setenv("MUSICNEST_KEY", "k")
    return Agent(FakeSpeaker())


def script(agent, monkeypatch, *responses):
    queue = list(responses)
    monkeypatch.setattr(agent, "_create", lambda: queue.pop(0))


def test_plain_answer(agent, monkeypatch):
    script(agent, monkeypatch, resp("end_turn", text("今天周一")))
    assert asyncio.run(agent.answer("今天星期几")) == "今天周一"


def test_play_song_defers_playback_until_after_reply(agent, monkeypatch):
    monkeypatch.setattr(
        agent,
        "_resolve",
        lambda q: {"url": "http://10.0.0.5:8080/api/play/kuwo/1?key=k", "platform": "kuwo",
                   "track": {"name": "晴天", "artists": [{"name": "周杰伦"}]}},
    )
    script(
        agent, monkeypatch,
        resp("tool_use", tool("play_song", {"query": "晴天"})),
        resp("end_turn", text("为你播放晴天")),
    )
    reply = asyncio.run(agent.answer("放首晴天"))
    assert reply == "为你播放晴天"
    assert agent.speaker.calls == []          # nothing played yet
    asyncio.run(agent.after_reply())
    assert agent.speaker.calls == [("play", "http://10.0.0.5:8080/api/play/kuwo/1?key=k")]
    # tool_result went back paired with the call
    assert agent.messages[2]["content"][0]["tool_use_id"] == "t1"


def test_handover_to_stock_assistant_is_silent_and_not_echoed(agent, monkeypatch):
    script(agent, monkeypatch, resp("tool_use", tool("ask_xiaoai", {"command": "明早七点叫我"})))
    assert asyncio.run(agent.answer("明早七点叫我")) == ""
    assert agent.speaker.calls == [("ask", "明早七点叫我")]
    assert agent.is_echo_of_handover("明早七点叫我")
    assert not agent.is_echo_of_handover("别的话")


def test_refusal_is_spoken_politely(agent, monkeypatch):
    script(agent, monkeypatch, resp("refusal"))
    assert asyncio.run(agent.answer("x")) == "这个问题我没法回答。"


def test_history_resets_after_idle(agent, monkeypatch):
    script(agent, monkeypatch, resp("end_turn", text("a")), resp("end_turn", text("b")))
    asyncio.run(agent.answer("1"))
    agent.last_turn -= agent.memory_seconds + 1
    asyncio.run(agent.answer("2"))
    assert [m["content"] for m in agent.messages if m["role"] == "user"] == ["2"]


def test_request_is_accepted_by_the_sdk(agent):
    accepted = inspect.signature(agent.client.beta.messages.create).parameters
    for key in ("model", "max_tokens", "system", "messages", "tools", "output_config", "betas", "fallbacks"):
        assert key in accepted
    assert agent.model == "claude-opus-5-5"
    assert all(t["strict"] and t["input_schema"]["additionalProperties"] is False for t in TOOLS)


def test_proxy_scoped_to_client(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("CLAUDE_PROXY", "http://127.0.0.1:1080")
    before = dict(agent_mod.os.environ)
    a = Agent(FakeSpeaker())
    assert type(a.client._client).__name__ == "_DefaultHttpxClient"
    assert dict(agent_mod.os.environ) == before  # no process-wide proxy
