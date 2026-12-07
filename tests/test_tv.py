import asyncio

import pytest

from tv import TV, parse_apps


class FakeAdb:
    """Records adb argv; answers like a reachable, awake TV unless told otherwise."""

    def __init__(self, state="device", awake=True, monkey_ok=("LEANBACK_LAUNCHER",)):
        self.state = state
        self.awake = awake
        self.monkey_ok = monkey_ok
        self.volume = 14
        self.calls = []

    async def __call__(self, *args):
        self.calls.append(args)
        if args[-1] == "get-state":
            return (0, self.state) if self.state == "device" else (1, f"error: device {self.state}")
        if args[0] == "connect":
            return 0, "connected"
        shell = args[3:]
        if shell[:2] == ("input", "keyevent"):
            if "KEYCODE_SLEEP" in shell:
                self.awake = False
            if "KEYCODE_WAKEUP" in shell:
                self.awake = True
            return 0, ""
        if shell[:2] == ("dumpsys", "power"):
            return 0, f"  mWakefulness={'Awake' if self.awake else 'Asleep'}"
        if shell[:2] == ("dumpsys", "audio"):
            return 0, (f"- STREAM_RING:\n   Max: 15\n   streamVolume:3\n"
                       f"- STREAM_MUSIC:\n   Muted: false\n   Min: 0\n   Max: 100\n"
                       f"   streamVolume:{self.volume}\n")
        if shell[:3] == ("cmd", "media_session", "volume"):
            self.volume = int(shell[-1])
            return 0, ""
        if shell[0] == "monkey":
            ok = any(c in shell[4] for c in self.monkey_ok)
            return 0, "Events injected: 1" if ok else "No activities found to run"
        return 1, "?"


@pytest.fixture()
def tv():
    t = TV("10.0.0.9:5555", {"ElderTV": "org.eldertv.tv", "B站": "com.xiaodianshi.tv.yst"})
    t._run = FakeAdb()
    t.settle = 0
    return t


def keyevents(t):
    return [c[3:] for c in t._run.calls if c[3:5] == ("input", "keyevent")]


def test_parse_apps_skips_junk():
    assert parse_apps("ElderTV=org.eldertv.tv，B站 = com.xiaodianshi.tv.yst, bad, x=rm -rf;") == {
        "ElderTV": "org.eldertv.tv",
        "B站": "com.xiaodianshi.tv.yst",
    }


def test_from_env(monkeypatch):
    monkeypatch.delenv("TV_ADB", raising=False)
    assert TV.from_env() is None
    monkeypatch.setenv("TV_ADB", "10.0.0.9")
    monkeypatch.setenv("TV_APPS", "ElderTV=org.eldertv.tv")
    t = TV.from_env()
    assert t.serial == "10.0.0.9:5555" and t.apps == {"ElderTV": "org.eldertv.tv"}


def test_tool_schema_lists_apps(tv):
    schema = tv.tool()
    assert schema["strict"] and schema["input_schema"]["additionalProperties"] is False
    assert schema["input_schema"]["properties"]["app"]["enum"] == ["", "ElderTV", "B站"]


def test_volume_is_set_relative_to_current_and_read_back(tv):
    assert asyncio.run(tv.control("volume_up", "", 10)) == "电视音量 14 → 24（满格 100）"
    assert asyncio.run(tv.control("volume_down", "", 0)) == "电视音量 24 → 14（满格 100）"
    assert keyevents(tv) == []


def test_volume_is_clamped(tv):
    asyncio.run(tv.control("set_volume", "", 250))
    assert tv._run.volume == 100
    asyncio.run(tv.control("volume_down", "", 500))
    assert tv._run.volume == 0


def test_volume_not_taking_effect_is_reported(tv):
    fake = tv._run

    async def deaf(*args):
        if args[3:6] == ("cmd", "media_session", "volume"):
            return 0, ""
        return await fake(*args)

    tv._run = deaf
    assert asyncio.run(tv.control("set_volume", "", 30)) == "调音量没成功"


def test_mute_is_one_key(tv):
    asyncio.run(tv.control("mute", "", 5))
    assert keyevents(tv) == [("input", "keyevent", "KEYCODE_VOLUME_MUTE")]


def test_power_reports_checked_state(tv):
    assert asyncio.run(tv.control("off", "", 0)).startswith("电视已待机。")
    assert asyncio.run(tv.control("on", "", 0)) == "电视已打开"


def test_off_counts_a_vanished_tv_as_standby(tv):
    async def gone_after_sleep(*args):
        if args[3:5] == ("dumpsys", "power"):
            return 1, "error: device offline"
        return await FakeAdb()(*args)

    tv._run = gone_after_sleep
    assert "遥控器" in asyncio.run(tv.control("off", "", 0))


def test_on_when_unreachable_points_to_the_remote(tv):
    tv._run.state = "not found"
    reply = asyncio.run(tv.control("on", "", 0))
    assert "连不上" in reply and "遥控器" in reply


def test_power_says_when_state_did_not_change(tv):
    async def stuck(*args):
        if args[3:5] == ("dumpsys", "power"):
            return 0, "mWakefulness=Awake"
        return await FakeAdb()(*args)

    tv._run = stuck
    assert asyncio.run(tv.control("on", "", 0)) == "电视已打开"
    assert asyncio.run(tv.control("off", "", 0)) == "按键已发送，但电视状态没变"


def test_open_app_wakes_then_launches(tv):
    assert asyncio.run(tv.control("open_app", "B站", 1)) == "已打开B站"
    monkey = [c for c in tv._run.calls if c[3:4] == ("monkey",)]
    assert monkey[0][3:6] == ("monkey", "-p", "com.xiaodianshi.tv.yst")
    assert keyevents(tv) == [("input", "keyevent", "KEYCODE_WAKEUP")]


def test_open_app_falls_back_to_launcher_category(tv):
    tv._run.monkey_ok = ("intent.category.LAUNCHER",)
    assert asyncio.run(tv.control("open_app", "ElderTV", 1)) == "已打开ElderTV"


def test_unknown_app_never_reaches_adb(tv):
    assert "没有配置" in asyncio.run(tv.control("open_app", "rm -rf /", 1))
    assert tv._run.calls == []


def test_unreachable_and_unauthorized(tv):
    tv._run.state = "not found"
    assert "连不上" in asyncio.run(tv.control("home", "", 1))
    tv._run.state = "unauthorized"
    assert "允许" in asyncio.run(tv.control("home", "", 1))


def test_missing_adb_binary_is_reported_not_raised():
    t = TV("10.0.0.9:5555", {}, adb="/nonexistent/adb")
    assert "连不上" in asyncio.run(t.control("home", "", 1))
