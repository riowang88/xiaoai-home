"""Claude with three tools (four with a TV), over the official anthropic SDK.

Conversation history is kept for a few minutes so follow-ups work
("再大声点"), then dropped. It is only ever appended to — assistant turns go
back exactly as the API returned them — and reset as a whole, never trimmed.
"""

import asyncio
import json
import logging
import os
import time

import anthropic
import requests
from anthropic import DefaultHttpxClient

from radio import Radio, track_info
from tv import TV

log = logging.getLogger("agent")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOOL_ROUNDS = 4

DEFAULT_PROMPT = """你是家里的语音助手，住在一台小爱音箱里，和家人说话。
回答会被直接念出来：用口语，一般一两句话；不用列表、Markdown、表情符号，不念网址。
不确定就直说，不编造。
想听歌用 play_song；一首放完会自动接着放风格相近的歌。
暂停、继续、停止、换一首、调音量用 music_control。
闹钟、提醒、定时、倒计时、天气预报、控制家里的米家设备（灯、空调、窗帘等）这类事，
用 ask_xiaoai 把用户原话交给音箱自带的小爱去做，然后不用再说话。"""

TV_PROMPT = """
电视（开关、音量、暂停、打开某个应用）用 tv_control，不要交给小爱；做完简单说一声。"""

TOOLS = [
    {
        "name": "play_song",
        "description": (
            "在音箱上播放一首歌。query 填歌名，有歌手就写'歌名 歌手'；"
            "用户没指定歌时自己挑一首合适的。"
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "music_control",
        "description": (
            "控制音箱上的音乐。pause 暂停；resume 继续（会从头重放上一首）；stop 停止；"
            "next 换下一首风格相近的歌；volume 把音量设为 volume（0-100）。"
            "volume 以外的操作 volume 填 0。"
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["pause", "resume", "stop", "next", "volume"],
                },
                "volume": {"type": "integer"},
            },
            "required": ["action", "volume"],
            "additionalProperties": False,
        },
    },
    {
        "name": "ask_xiaoai",
        "description": (
            "把指令交给音箱自带的小爱执行：闹钟、提醒、定时、天气、米家设备控制等。"
            "command 填用户的原话。小爱会自己回答，调用后你不要再说话。"
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
            "additionalProperties": False,
        },
    },
]


def _starts_music(call):
    return call.name == "play_song" or (
        call.name == "music_control" and (call.input or {}).get("action") == "next"
    )


def _now_playing_line(track, new_seed):
    song = f"{track['artist']}的《{track['title']}》" if track["artist"] else f"《{track['title']}》"
    return f"好，放{song}" if new_seed else f"换一首，{song}"


def _secret(name):
    path = os.environ.get(f"{name}_FILE")
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.environ.get(name, "").strip()


class Agent:
    def __init__(self, speaker):
        self.speaker = speaker
        self.model = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
        self.effort = os.environ.get("CLAUDE_EFFORT", "low")
        self.max_tokens = int(os.environ.get("CLAUDE_MAX_TOKENS", "1024"))
        self.memory_seconds = int(os.environ.get("MEMORY_SECONDS", "300"))
        self.system = os.environ.get("SYSTEM_PROMPT") or DEFAULT_PROMPT
        self.tv = TV.from_env()
        self.tools = TOOLS + ([self.tv.tool()] if self.tv else [])
        if self.tv and not os.environ.get("SYSTEM_PROMPT"):
            self.system += TV_PROMPT
        self.use_fallbacks = os.environ.get("CLAUDE_FALLBACKS", "true").lower() != "false"

        self.music_url = os.environ.get("MUSICNEST_URL", "").rstrip("/")
        self.music_key = _secret("MUSICNEST_KEY")
        host = os.environ.get("MUSICNEST_URL", "").split("://")[-1].split("/")[0].split(":")[0]
        self.allowed_hosts = {host.lower()} if host else set()
        self.radio = Radio(speaker, self.music_url, self.music_key, self.allowed_hosts)

        kwargs = {"api_key": _secret("ANTHROPIC_API_KEY"), "timeout": 60.0}
        proxy = os.environ.get("CLAUDE_PROXY")
        if proxy:
            kwargs["http_client"] = DefaultHttpxClient(proxy=proxy)
        self.client = anthropic.Anthropic(**kwargs)

        self.messages = []
        self.last_turn = 0.0
        self.pending = None  # (url, track, new radio seed?) to play after the answer
        self.handed_over = None  # (command, time) given to the stock assistant

    # -- conversation --

    async def answer(self, text):
        now = time.monotonic()
        if now - self.last_turn > self.memory_seconds or len(self.messages) > 40:
            self.messages = []
        self.last_turn = now
        self.pending = None
        self.messages.append({"role": "user", "content": text})

        for _ in range(MAX_TOOL_ROUNDS):
            resp = await asyncio.to_thread(self._create)
            self.messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "refusal":
                log.warning("Claude 拒答: %s", resp.stop_details)
                return "这个问题我没法回答。"
            calls = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason != "tool_use" or not calls:
                return "".join(b.text for b in resp.content if b.type == "text")
            results, silent = [], False
            for call in calls:
                output, quiet = await self._run_tool(call.name, call.input)
                silent = silent or quiet
                results.append(
                    {"type": "tool_result", "tool_use_id": call.id, "content": output}
                )
            self.messages.append({"role": "user", "content": results})
            if silent:
                return ""  # the stock assistant answers this one itself
            if self.pending and all(_starts_music(c) for c in calls):
                # A song was found: say so in a few words ourselves. Another
                # round trip would add a second or more (several when the
                # proxy is slow), and Claude's own line tends to run long,
                # which delays the music by as long as it takes to read.
                reply = _now_playing_line(*self.pending[1:])
                self.messages.append({"role": "assistant", "content": reply})
                return reply
        return "我没处理好这个请求。"

    def _create(self):
        params = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": self.system,
            "messages": self.messages,
            "tools": self.tools,
            "output_config": {"effort": self.effort},
        }
        if self.use_fallbacks:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        try:
            return self.client.beta.messages.create(**params)
        except anthropic.RateLimitError:
            raise
        except anthropic.APIConnectionError:
            log.error("连不上 Claude（检查代理）")
            raise

    async def after_reply(self):
        """Start music only after the spoken confirmation, not over it."""
        pending, self.pending = self.pending, None
        if not pending:
            return
        url, track, seed = pending
        ok = await self.speaker.play_url(url, self.allowed_hosts)
        log.info("开始播放: %s", "ok" if ok else "失败")
        if seed:
            self.radio.start(track)  # a failed start is skipped like any other
        else:
            self.radio.skipped_to(track)

    def is_echo_of_handover(self, text):
        """The stock assistant may log our handed-over command as a transcript."""
        if not self.handed_over:
            return False
        command, at = self.handed_over
        return text == command and time.monotonic() - at < 15

    # -- tools --

    async def _run_tool(self, name, args):
        """Returns (text for Claude, whether we should stay silent)."""
        try:
            if name == "play_song":
                return await self._play_song(args.get("query", "")), False
            if name == "music_control":
                return await self._music_control(args.get("action"), args.get("volume")), False
            if name == "ask_xiaoai":
                command = args.get("command", "")
                self.handed_over = (command, time.monotonic())
                ok = await self.speaker.ask_xiaoai(command)
                return ("已交给小爱" if ok else "小爱没有接收"), ok
            if name == "tv_control" and self.tv:
                return await self.tv.control(
                    args.get("action"), args.get("app", ""), args.get("value", 0)
                ), False
        except Exception as e:
            log.exception("工具 %s 失败", name)
            return f"失败: {type(e).__name__}", False
        return "未知工具", False

    async def _play_song(self, query):
        if not (self.music_url and self.music_key):
            return "音乐服务没有配置"
        found = await asyncio.to_thread(self._resolve, query)
        if not found or not found.get("url"):
            return f"没找到能播放的《{query}》"
        track = track_info(found.get("track"), found.get("platform", ""), found.get("track_id", ""))
        track["title"] = track["title"] or query
        self.pending = (found["url"], track, True)
        # Never log the URL: it carries the listener key.
        log.info("找到: %s - %s (%s)", track["title"], track["artist"], found.get("platform"))
        return json.dumps(
            {"找到": track["title"], "歌手": track["artist"], "说明": "你回答后会自动开始播放"},
            ensure_ascii=False,
        )

    def _resolve(self, query):
        r = requests.get(
            f"{self.music_url}/api/quick",
            params={"q": query, "format": "json"},
            headers={"X-API-Key": self.music_key},
            timeout=15,
        )
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    async def _music_control(self, action, volume):
        if action == "volume":
            ok, v = await self.speaker.set_volume(volume)
            return f"音量已设为 {v}" if ok else "调音量失败"
        if action == "pause":
            self.radio.pause()
            return "已暂停" if await self.speaker.pause() else "暂停失败"
        if action == "stop":
            self.radio.stop()
            return "已停止" if await self.speaker.stop() else "停止失败"
        if action == "resume":
            ok = await self.speaker.resume(self.allowed_hosts)
            if ok:
                self.radio.restarted()
            return "从头重放上一首" if ok else "没有可以继续的歌"
        if action == "next":
            if not self.radio.seed:
                return "还没有在放歌，用 play_song 挑一首"
            track = await self.radio.take_next()
            if not track:
                return "没找到下一首"
            self.pending = (self.radio.play_url(track), track, False)
            return json.dumps(
                {"下一首": track["title"], "歌手": track["artist"], "说明": "你回答后会自动开始播放"},
                ensure_ascii=False,
            )
        return "不支持的操作"
