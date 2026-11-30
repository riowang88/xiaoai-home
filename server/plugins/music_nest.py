"""Music via MusicNest (MusicBot-Go), played by the speaker's own player.

Two tools for the LLM:
  play_song(query)              search MusicNest, start the stream on the speaker
  music_control(action, volume) pause / resume / stop / volume

MusicNest resolves the query (library first, then a track that actually
streams) and returns a play URL carrying its listener key. The URL is handed
to the bridge's control endpoint, which runs the speaker's native
``player_play_url`` — the speaker fetches the stream itself, at full quality,
instead of it being squeezed through the voice channel.

Config (data/.config.yaml):
  plugins:
    music_nest:
      base_url: http://<NAS_IP>:<MUSICNEST_PORT>   # the address the SPEAKER can reach
      api_key_file: /run/secrets/musicnest_key
      bridge_url: http://xiaoai-bridge:4400
      control_token_file: /run/secrets/control_token

``base_url`` must be the LAN address: MusicNest builds the play URL from the
host it was called on, and a URL pointing at 127.0.0.1 would send the speaker
to itself.
"""

import asyncio
import os

import requests

from plugins_func.register import register_function, ToolType, ActionResponse, Action

TAG = __name__

PLAY_SONG_DESC = {
    "type": "function",
    "function": {
        "name": "play_song",
        "description": (
            "在音箱上播放一首歌。用户说'放首歌''播放某某的某某''来点音乐'时调用。"
            "query 填歌名，有歌手就写成'歌名 歌手'；用户没指定歌时自己挑一首合适的。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "歌名，可带歌手，如'晴天 周杰伦'"}
            },
            "required": ["query"],
        },
    },
}

MUSIC_CONTROL_DESC = {
    "type": "function",
    "function": {
        "name": "music_control",
        "description": (
            "控制音箱上的音乐：pause 暂停，resume 继续（会从头重放上一首），stop 停止，"
            "volume 调音量（0-100）。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["pause", "resume", "stop", "volume"]},
                "volume": {"type": "integer", "description": "action 为 volume 时的音量 0-100"},
            },
            "required": ["action"],
        },
    },
}


def _read_secret(cfg, key):
    path = cfg.get(f"{key}_file")
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return (cfg.get(key) or "").strip()


def _cfg(conn):
    cfg = conn.config.get("plugins", {}).get("music_nest", {})
    return {
        "base_url": (cfg.get("base_url") or "").rstrip("/"),
        "api_key": _read_secret(cfg, "api_key"),
        "bridge_url": (cfg.get("bridge_url") or "http://xiaoai-bridge:4400").rstrip("/"),
        "token": _read_secret(cfg, "control_token"),
        "timeout": float(cfg.get("timeout", 15)),
    }


def _bridge(cfg, path, body=None):
    r = requests.post(
        f"{cfg['bridge_url']}{path}",
        json=body or {},
        headers={"Authorization": f"Bearer {cfg['token']}"},
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


def _resolve(cfg, query):
    r = requests.get(
        f"{cfg['base_url']}/api/quick",
        params={"q": query, "format": "json"},
        headers={"X-API-Key": cfg["api_key"]},
        timeout=cfg["timeout"],
    )
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def _describe(track):
    track = track or {}
    name = track.get("name") or track.get("title") or ""
    artists = track.get("artists") or []
    if isinstance(artists, list):
        artists = "、".join(a.get("name", "") for a in artists if isinstance(a, dict))
    return f"{name} - {artists}" if name and artists else name


@register_function("play_song", PLAY_SONG_DESC, ToolType.SYSTEM_CTL)
async def play_song(conn, query: str):
    cfg = _cfg(conn)
    if not (cfg["base_url"] and cfg["api_key"] and cfg["token"]):
        conn.logger.bind(tag=TAG).error("music_nest 未配置 base_url / api_key / control_token")
        return ActionResponse(Action.RESPONSE, None, "音乐服务还没配置好。")
    try:
        found = await asyncio.to_thread(_resolve, cfg, query)
        if not found or not found.get("url"):
            return ActionResponse(Action.RESPONSE, None, f"没找到能播放的《{query}》。")
        await asyncio.to_thread(_bridge, cfg, "/speaker/play", {"url": found["url"]})
    except requests.RequestException as e:
        # Never log the URL: it carries the listener key.
        conn.logger.bind(tag=TAG).error(f"播放失败: {type(e).__name__}")
        return ActionResponse(Action.RESPONSE, None, "播放失败了，音乐服务暂时连不上。")
    title = _describe(found.get("track")) or query
    conn.logger.bind(tag=TAG).info(f"播放: {title} ({found.get('platform')})")
    return ActionResponse(Action.RESPONSE, None, f"为你播放{title}")


@register_function("music_control", MUSIC_CONTROL_DESC, ToolType.SYSTEM_CTL)
async def music_control(conn, action: str, volume: int = None):
    cfg = _cfg(conn)
    if not cfg["token"]:
        return ActionResponse(Action.RESPONSE, None, "音乐服务还没配置好。")
    try:
        if action == "volume":
            if volume is None:
                return ActionResponse(Action.RESPONSE, None, "要调到多少音量？")
            res = await asyncio.to_thread(_bridge, cfg, "/speaker/volume", {"volume": volume})
            return ActionResponse(Action.RESPONSE, None, f"音量调到{res.get('volume', volume)}")
        if action not in ("pause", "resume", "stop"):
            return ActionResponse(Action.RESPONSE, None, "这个操作我不会。")
        await asyncio.to_thread(_bridge, cfg, f"/speaker/{action}")
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 409:
            return ActionResponse(Action.RESPONSE, None, "现在没有可以继续的歌。")
        conn.logger.bind(tag=TAG).error(f"音乐控制失败: {e}")
        return ActionResponse(Action.RESPONSE, None, "操作失败了。")
    except requests.RequestException as e:
        conn.logger.bind(tag=TAG).error(f"音乐控制失败: {type(e).__name__}")
        return ActionResponse(Action.RESPONSE, None, "连不上音箱。")
    return ActionResponse(Action.RESPONSE, None, {"pause": "已暂停", "resume": "继续播放", "stop": "已停止"}[action])
