"""Speaker control endpoint for the open-xiaoai xiaozhi bridge.

The xiaozhi server decides *what* to do (Claude picks a tool), but only the
bridge holds the connection to the speaker. This tiny HTTP server, running in
the bridge's own event loop, is how the server reaches the speaker:

    POST /speaker/play    {"url": "http://..."}  play a stream natively
    POST /speaker/pause                          pause (a URL stream stops)
    POST /speaker/resume                         replay the last URL
    POST /speaker/stop
    POST /speaker/volume  {"volume": 0-100}
    GET  /speaker/status

Every request needs ``Authorization: Bearer $CONTROL_TOKEN``. Commands end up
in a root shell on the speaker, so the URL is checked against an allowlist of
hosts and may not contain anything the shell or the JSON quoting could read.

Stdlib only: the bridge image has no web framework and does not need one.
"""

import asyncio
import hmac
import json
import os
import re
from urllib.parse import urlsplit

from xiaozhi.ref import get_speaker

def _token():
    path = os.environ.get("CONTROL_TOKEN_FILE")
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.environ.get("CONTROL_TOKEN", "").strip()


TOKEN = _token()
PORT = int(os.environ.get("CONTROL_PORT", "4400"))
ALLOWED_HOSTS = {
    h.strip().lower()
    for h in os.environ.get("CONTROL_ALLOWED_HOSTS", "").split(",")
    if h.strip()
}
# Characters a URL from MusicNest actually uses. No quotes, spaces, `$`,
# backticks or backslashes: the URL is embedded in a single-quoted shell word.
SAFE_URL = re.compile(r"^[A-Za-z0-9._~:/?#\[\]@!&()*+,;=%-]+$")
MAX_BODY = 8192

_last_url = None


def check_url(url):
    if not isinstance(url, str) or len(url) > 2048 or not SAFE_URL.match(url):
        return "url contains characters that are not allowed"
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return "only http(s) urls"
    host = (parts.hostname or "").lower()
    if not ALLOWED_HOSTS or host not in ALLOWED_HOSTS:
        return f"host {host!r} is not in CONTROL_ALLOWED_HOSTS"
    return None


def _end_conversation():
    """Stop listening once music starts.

    Otherwise the bridge keeps the continuous-conversation session open, VAD
    hears the song as speech, and the assistant starts answering the lyrics.
    on_interrupt bumps the session and makes the next TTS end start nothing;
    the wake word is still live and stops the music (config.before_wakeup).
    """
    from xiaozhi.event import EventManager

    EventManager.on_interrupt()


async def _ubus(method, payload):
    body = json.dumps(payload, separators=(",", ":"))
    res = await get_speaker().run_shell(f"ubus call mediaplayer {method} '{body}'")
    out = getattr(res, "stdout", "") or ""
    return '"code": 0' in out or '"code":0' in out, out


async def _status():
    ok, out = await _ubus("player_get_play_status", {})
    try:
        info = json.loads(json.loads(out)["info"])
    except (ValueError, KeyError, TypeError):
        info = {}
    return {"ok": ok, "status": info.get("status"), "volume": info.get("volume")}


async def handle(method, path, body):
    global _last_url
    if method == "GET" and path == "/speaker/status":
        return 200, await _status()
    if method != "POST":
        return 405, {"error": "method not allowed"}

    if path == "/speaker/play":
        url = body.get("url")
        err = check_url(url)
        if err:
            return 400, {"error": err}
        ok, _ = await _ubus(
            "player_play_url", {"url": url, "type": 1, "media": "common"}
        )
        if ok:
            _last_url = url
            _end_conversation()
        return (200 if ok else 502), {"ok": ok}
    if path in ("/speaker/pause", "/speaker/stop"):
        action = "pause" if path.endswith("pause") else "stop"
        ok, _ = await _ubus(
            "player_play_operation", {"action": action, "media": "common"}
        )
        return (200 if ok else 502), {"ok": ok}
    if path == "/speaker/resume":
        # A paused URL stream reports status 0 and does not come back on
        # "play"/"resume"/"toggle" (tested on LX06 1.94.13): replay it.
        if not _last_url:
            return 409, {"error": "nothing to resume"}
        ok, _ = await _ubus(
            "player_play_url", {"url": _last_url, "type": 1, "media": "common"}
        )
        if ok:
            _end_conversation()
        return (200 if ok else 502), {"ok": ok, "restarted": True}
    if path == "/speaker/volume":
        try:
            volume = max(0, min(100, int(body.get("volume"))))
        except (TypeError, ValueError):
            return 400, {"error": "volume must be 0-100"}
        ok, _ = await _ubus("player_set_volume", {"volume": volume})
        return (200 if ok else 502), {"ok": ok, "volume": volume}
    return 404, {"error": "not found"}


async def _serve(reader, writer):
    status, payload = 400, {"error": "bad request"}
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        lines = head.decode("latin-1").split("\r\n")
        method, target, _ = lines[0].split(" ", 2)
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        length = int(headers.get("content-length") or 0)
        if length > MAX_BODY:
            raise ValueError("body too large")
        raw = await asyncio.wait_for(reader.readexactly(length), 5) if length else b""
        auth = headers.get("authorization", "")
        if not TOKEN or not hmac.compare_digest(auth, f"Bearer {TOKEN}"):
            status, payload = 401, {"error": "unauthorized"}
        else:
            body = json.loads(raw) if raw else {}
            if not isinstance(body, dict):
                raise ValueError("body must be an object")
            status, payload = await handle(method, target.split("?")[0], body)
    except Exception as e:  # never let one request take the bridge down
        payload = {"error": f"bad request: {e}"}
    data = json.dumps(payload, ensure_ascii=False).encode()
    reason = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found",
              405: "Method Not Allowed", 409: "Conflict", 502: "Bad Gateway"}.get(status, "OK")
    writer.write(
        f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode() + data
    )
    try:
        await writer.drain()
    finally:
        writer.close()


async def start_control_server():
    if not TOKEN:
        print("⚠️  CONTROL_TOKEN 未设置，音箱控制接口不启动")
        return
    server = await asyncio.start_server(_serve, "0.0.0.0", PORT)
    print(f"✅ 音箱控制接口: 0.0.0.0:{PORT}，允许的音乐主机: {sorted(ALLOWED_HOSTS)}")
    async with server:
        await server.serve_forever()
