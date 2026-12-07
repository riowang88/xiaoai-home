"""Everything we make the speaker do, as shell commands over open-xiaoai.

Each command runs in a root shell on the speaker, so every value that
reaches one goes through ``shell_quote`` or ``check_url``.
"""

import asyncio
import json
import logging
import re
from urllib.parse import urlsplit

log = logging.getLogger("speaker")

# Characters a MusicNest URL actually uses. No quotes, spaces, `$`,
# backticks or backslashes.
SAFE_URL = re.compile(r"^[A-Za-z0-9._~:/?#\[\]@!&()*+,;=%-]+$")
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
MAX_SPOKEN_CHARS = 400
# player_play_status: {"code": 0, "info": "{ \"status\": 1 }"}
PLAY_STATUS = re.compile(r'status\\?"\s*:\s*(\d+)')


def shell_quote(text):
    """Single-quote ``text`` for /bin/sh."""
    return "'" + text.replace("'", "'\\''") + "'"


def spoken(text):
    """What the TTS should read: no emoji, no markdown, bounded length."""
    text = EMOJI.sub("", text or "")
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_SPOKEN_CHARS]


def check_url(url, allowed_hosts):
    if not isinstance(url, str) or len(url) > 2048 or not SAFE_URL.match(url):
        return "url contains characters that are not allowed"
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return "only http(s) urls"
    host = (parts.hostname or "").lower()
    if host not in allowed_hosts:
        return f"host {host!r} is not allowed"
    return None


class Speaker:
    def __init__(self, run_shell):
        self._run_shell = run_shell
        self.last_url = None
        # Cleared while the stock assistant restarts; anything that needs
        # its TTS or NLP waits for it.
        self.ready = asyncio.Event()
        self.ready.set()

    async def sh(self, script, timeout_ms=10_000):
        raw = await self._run_shell(script, float(timeout_ms))
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            log.warning("run_shell: %s", raw)
            return {"stdout": "", "stderr": str(raw), "exit_code": -1}

    async def _ubus(self, obj, method, payload):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        res = await self.sh(f"ubus call {obj} {method} {shell_quote(body)}")
        out = res.get("stdout", "")
        return '"code": 0' in out or '"code":0' in out

    async def abort_xiaoai(self):
        """Cut off the stock assistant's own answer.

        Restarting its dialog service is what open-xiaoai does; it takes
        1-2 s, during which the speaker's TTS is unavailable, so wait it out.
        """
        self.ready.clear()
        try:
            await self.sh("/etc/init.d/mico_aivs_lab restart >/dev/null 2>&1", 15_000)
            await asyncio.sleep(1.5)
        finally:
            self.ready.set()

    async def say(self, text):
        text = spoken(text)
        if text:
            await self.ready.wait()
            await self.sh(f"/usr/sbin/tts_play.sh {shell_quote(text)}", 120_000)

    async def ask_xiaoai(self, command):
        """Hand a command to the stock assistant (alarms, timers, devices)."""
        await self.ready.wait()
        return await self._ubus(
            "mibrain", "ai_service", {"tts": 1, "nlp": 1, "nlp_text": command[:200]}
        )

    async def play_url(self, url, allowed_hosts):
        err = check_url(url, allowed_hosts)
        if err:
            raise ValueError(err)
        ok = await self._ubus(
            "mediaplayer", "player_play_url", {"url": url, "type": 1, "media": "common"}
        )
        if ok:
            self.last_url = url
        return ok

    async def play_status(self):
        """1 while something plays, 0 otherwise (paused and finished alike)."""
        res = await self.sh("ubus call mediaplayer player_play_status", 5_000)
        m = PLAY_STATUS.search(res.get("stdout", ""))
        return int(m.group(1)) if m else None

    async def pause(self):
        return await self._ubus(
            "mediaplayer", "player_play_operation", {"action": "pause", "media": "common"}
        )

    async def stop(self):
        return await self._ubus(
            "mediaplayer", "player_play_operation", {"action": "stop", "media": "common"}
        )

    async def resume(self, allowed_hosts):
        # A paused URL stream reports status 0 and comes back on neither
        # "play", "resume" nor "toggle" (LX06 1.94.13): replay it.
        if not self.last_url:
            return False
        return await self.play_url(self.last_url, allowed_hosts)

    async def set_volume(self, volume):
        volume = max(0, min(100, int(volume)))
        ok = await self._ubus("mediaplayer", "player_set_volume", {"volume": volume})
        return ok, volume
