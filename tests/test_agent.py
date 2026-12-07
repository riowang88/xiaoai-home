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
    a = Agent(FakeSpeaker())
    a.radio._post = lambda body: {"tracks": []}  # no network from the radio
    return a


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
    # One Claude call only: the spoken line is ours, short.
    script(agent, monkeypatch, resp("tool_use", tool("play_song", {"query": "晴天"})))
    reply = asyncio.run(agent.answer("放首晴天"))
    assert reply == "好，放周杰伦的《晴天》"
    assert agent.messages[-1] == {"role": "assistant", "content": reply}
    assert agent.speaker.calls == []          # nothing played yet
    asyncio.run(agent.after_reply())
    assert agent.speaker.calls == [("play", "http://10.0.0.5:8080/api/play/kuwo/1?key=k")]
    # tool_result went back paired with the call
    assert agent.messages[2]["content"][0]["tool_use_id"] == "t1"
    # ...and the radio is seeded with it
    assert agent.radio.active and agent.radio.seed["title"] == "晴天"
    assert agent.radio.seed["artist"] == "周杰伦"


def test_next_plays_a_radio_track_after_the_reply(agent, monkeypatch):
    agent.radio.seed = {"title": "晴天", "artist": "周杰伦"}
    agent.radio.queue = [{"title": "七里香", "artist": "周杰伦", "platform": "kuwo",
                          "id": "94237", "duration_ms": 299000}]
    script(agent, monkeypatch, resp("tool_use", tool("music_control", {"action": "next", "volume": 0})))
    assert asyncio.run(agent.answer("换一首")) == "换一首，周杰伦的《七里香》"
    assert agent.speaker.calls == []

    async def go():
        await agent.after_reply()
        agent.radio.stop()

    asyncio.run(go())
    assert agent.speaker.calls == [("play", "http://10.0.0.5:8080/api/play/kuwo/94237?key=k")]
    assert agent.radio.current["title"] == "七里香"


def test_song_not_found_goes_back_to_claude(agent, monkeypatch):
    monkeypatch.setattr(agent, "_resolve", lambda q: None)
    script(
        agent, monkeypatch,
        resp("tool_use", tool("play_song", {"query": "不存在的歌"})),
        resp("end_turn", text("没找到这首")),
    )
    assert asyncio.run(agent.answer("放首不存在的歌")) == "没找到这首"


def test_next_without_a_song_asks_for_one(agent):
    out = asyncio.run(agent._music_control("next", 0))
    assert "play_song" in out and agent.pending is None


def test_pause_and_stop_reach_the_radio(agent):
    agent.radio.active = True
    asyncio.run(agent._music_control("pause", 0))
    assert agent.radio.paused
    asyncio.run(agent._music_control("stop", 0))
    assert not agent.radio.active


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


def test_tv_tool_only_when_configured(agent, monkeypatch):
    assert [t["name"] for t in agent.tools] == [t["name"] for t in TOOLS]
    monkeypatch.setenv("TV_ADB", "10.0.0.9:5555")
    monkeypatch.setenv("TV_APPS", "ElderTV=org.eldertv.tv")
    a = Agent(FakeSpeaker())
    assert a.tools[-1]["name"] == "tv_control" and "tv_control" in a.system
    seen = []

    async def control(action, app, value):
        seen.append((action, app, value))
        return "电视音量 14 → 24（满格 100）"

    a.tv.control = control
    script(
        a, monkeypatch,
        resp("tool_use", tool("tv_control", {"action": "volume_up", "app": "", "value": 10})),
        resp("end_turn", text("调大了")),
    )
    assert asyncio.run(a.answer("电视大声点")) == "调大了"
    assert seen == [("volume_up", "", 10)]
