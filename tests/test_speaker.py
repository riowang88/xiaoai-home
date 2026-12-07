import asyncio
import json
import subprocess

import pytest

from speaker import Speaker, check_url, shell_quote, spoken

HOSTS = {"10.0.0.5"}


@pytest.mark.parametrize(
    "text",
    ["it's", "a'; reboot; '", "$(reboot)", "`reboot`", 'say "hi"', "back\\slash", "多行\n文本"],
)
def test_shell_quote_round_trips_through_sh(text):
    out = subprocess.run(["sh", "-c", f"printf %s {shell_quote(text)}"], capture_output=True, text=True)
    assert out.stdout == text


def test_spoken_strips_emoji_and_markdown():
    assert spoken("**你好呀**，很高兴见到你！😊") == "你好呀，很高兴见到你！"
    assert len(spoken("啊" * 1000)) == 400


def test_musicnest_url_allowed():
    assert check_url("http://10.0.0.5:8080/api/play/kuwo/1?key=abc-1_X&quality=lossless", HOSTS) is None


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5:8080/a'; reboot; '",
        "http://10.0.0.5:8080/$(reboot)",
        "http://10.0.0.5:8080/`reboot`",
        'http://10.0.0.5:8080/a"b',
        "http://10.0.0.5:8080/a b",
        "http://evil.example/x.mp3",
        "file:///etc/shadow",
        None,
        "http://10.0.0.5/" + "a" * 3000,
    ],
)
def test_bad_urls_refused(url):
    assert check_url(url, HOSTS) is not None


def test_empty_allowlist_refuses_everything():
    assert check_url("http://10.0.0.5/x", set()) is not None


class FakeShell:
    def __init__(self):
        self.calls = []

    async def __call__(self, script, timeout):
        self.calls.append(script)
        return json.dumps({"stdout": '{"code": 0}', "stderr": "", "exit_code": 0})


def test_play_url_quotes_json_and_remembers_url():
    sh = FakeShell()
    sp = Speaker(sh)
    ok = asyncio.run(sp.play_url("http://10.0.0.5:8080/api/play/kuwo/1?key=k", HOSTS))
    assert ok and sp.last_url.endswith("key=k")
    assert sh.calls[0].startswith("ubus call mediaplayer player_play_url '{")


@pytest.mark.parametrize(
    "stdout,status",
    [
        # Verbatim from an LX06 on 1.94.13.
        ('{\n\t"code": 0,\n\t"info": "{ \\"status\\": 1 }"\n}\n', 1),
        ('{\n\t"code": 0,\n\t"info": "{ \\"status\\": 0 }"\n}\n', 0),
        ("Command failed: Request timed out", None),
    ],
)
def test_play_status_parses_ubus_output(stdout, status):
    async def shell(script, timeout):
        assert script == "ubus call mediaplayer player_play_status"
        return json.dumps({"stdout": stdout, "stderr": "", "exit_code": 0})

    assert asyncio.run(Speaker(shell).play_status()) == status


def test_play_url_refuses_foreign_host():
    with pytest.raises(ValueError):
        asyncio.run(Speaker(FakeShell()).play_url("http://evil.example/a.mp3", HOSTS))


def test_say_waits_for_restart_and_quotes():
    sh = FakeShell()
    sp = Speaker(sh)

    async def run():
        await sp.abort_xiaoai()
        await sp.say("它说 'hi' 😊")

    asyncio.run(run())
    assert "mico_aivs_lab restart" in sh.calls[0]
    assert sh.calls[1] == "/usr/sbin/tts_play.sh '它说 '\\''hi'\\'''"
