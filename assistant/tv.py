"""An Android TV over LAN ADB: power, volume, a few keys, launching apps.

Configured by two environment variables, both optional; without TV_ADB
there is no TV tool at all.

  TV_ADB   the TV's address, e.g. <TV_IP>:5555 (network debugging on)
  TV_APPS  spoken name → package, e.g. "ElderTV=org.eldertv.tv,B站=com.xiaodianshi.tv.yst"

The first connection makes the TV ask "allow USB debugging?". Someone has to
accept it once (tick "always allow"); the key lives in ~/.android, which the
compose file keeps on disk so a new container does not ask again.

Waking a TV only works while its network is up. Many TVs (the TCL this was
tested on among them) drop Wi-Fi in standby, so "off" is one-way: the reply
says the remote is needed to turn it back on, and "on" says so too.

Volume is set directly (cmd media_session), not by key presses: on a 0-100
scale one press moves it by 1, which nobody hears.
"""

import asyncio
import logging
import os
import re

log = logging.getLogger("tv")

KEYS = {
    "on": "KEYCODE_WAKEUP",
    "off": "KEYCODE_SLEEP",
    "mute": "KEYCODE_VOLUME_MUTE",
    "play_pause": "KEYCODE_MEDIA_PLAY_PAUSE",
    "home": "KEYCODE_HOME",
    "back": "KEYCODE_BACK",
}
VOLUME_ACTIONS = ("volume_up", "volume_down", "set_volume")
ACTIONS = (*KEYS, *VOLUME_ACTIONS, "open_app")
MUSIC = re.compile(r"- STREAM_MUSIC:.*?Max: (\d+).*?streamVolume:(\d+)", re.S)
REMOTE_NEEDED = "这台电视待机后会断网，语音开不了机，得用遥控器"
PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")


def parse_apps(spec):
    """"名字=包名,名字=包名" → {名字: 包名}; malformed entries are skipped."""
    apps = {}
    for item in (spec or "").replace("，", ",").split(","):
        name, sep, package = item.partition("=")
        name, package = name.strip(), package.strip()
        if sep and name and PACKAGE.match(package):
            apps[name] = package
        elif item.strip():
            log.warning("TV_APPS 里这一项看不懂，跳过: %r", item.strip())
    return apps


class TV:
    def __init__(self, serial, apps, adb="adb", timeout=8.0):
        self.serial = serial
        self.apps = apps
        self.adb = adb
        self.timeout = timeout
        self.settle = 1.5  # seconds before reading the power state back

    @classmethod
    def from_env(cls):
        serial = os.environ.get("TV_ADB", "").strip()
        if not serial:
            return None
        if ":" not in serial:
            serial += ":5555"
        return cls(serial, parse_apps(os.environ.get("TV_APPS")))

    def tool(self):
        apps = "、".join(self.apps) or "无"
        return {
            "name": "tv_control",
            "description": (
                "控制客厅的电视。action: on 唤醒，off 待机（待机后只能用遥控器开机，"
                "用户明确要关电视才用），volume_up/volume_down 把音量调高/调低 value"
                "（满格 100，'大声点'一般 10），set_volume 把音量设为 value（0-100），"
                "mute 静音切换，play_pause 暂停/继续播放，home 回主页，back 返回，"
                f"open_app 打开应用，app 填其中之一：{apps}。"
                "用不到的参数：app 填空字符串，value 填 0。"
            ),
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "app": {"type": "string", "enum": ["", *self.apps]},
                    "value": {"type": "integer"},
                },
                "required": ["action", "app", "value"],
                "additionalProperties": False,
            },
        }

    # -- adb --

    async def _run(self, *args):
        """Returns (exit code, output). Never raises for adb's own failures."""
        try:
            proc = await asyncio.create_subprocess_exec(
                self.adb, *args,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )
        except FileNotFoundError:
            return 127, "adb not installed"
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), self.timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return 124, "timeout"
        return proc.returncode, out.decode("utf-8", "replace").strip()

    async def _state(self):
        _, out = await self._run("-s", self.serial, "get-state")
        return out.splitlines()[-1].strip() if out else ""

    async def _connect(self):
        """None when ready, else a reason Claude can say."""
        if await self._state() == "device":
            return None
        _, out = await self._run("connect", self.serial)
        state = await self._state()
        if state == "device":
            return None
        if "unauthorized" in (state + out):
            return "电视还没允许这台主机调试，需要在电视上点一次'允许'"
        log.warning("连不上电视: %s / %s", out, state)
        return "电视连不上，可能已经彻底关机或断网了"

    async def _shell(self, *args):
        return await self._run("-s", self.serial, "shell", *args)

    async def _awake(self):
        _, out = await self._shell("dumpsys", "power")
        m = re.search(r"mWakefulness=(\w+)", out)
        return m.group(1) == "Awake" if m else None

    async def _volume(self):
        """(current, max) of the music stream, or None."""
        _, out = await self._shell("dumpsys", "audio")
        m = MUSIC.search(out)
        return (int(m.group(2)), int(m.group(1))) if m else None

    async def _set_volume(self, action, value):
        now = await self._volume()
        if not now:
            return "读不到电视音量"
        current, top = now
        value = int(value or 0)
        if action == "set_volume":
            target = value
        else:
            step = value if value > 0 else 10
            target = current + step if action == "volume_up" else current - step
        target = max(0, min(target, top))
        await self._shell("cmd", "media_session", "volume", "--stream", "3", "--set", str(target))
        after = await self._volume()
        if not after or after[0] != target:
            log.warning("设音量 %s 失败，读回 %s", target, after)
            return "调音量没成功"
        return f"电视音量 {current} → {target}（满格 {top}）"

    # -- the tool --

    async def control(self, action, app="", value=0):
        if action not in ACTIONS:
            return "不支持的电视操作"
        if action == "open_app" and app not in self.apps:
            return f"没有配置叫'{app}'的应用"
        problem = await self._connect()
        if problem:
            return f"{problem}。{REMOTE_NEEDED}" if action == "on" else problem

        if action == "open_app":
            await self._shell("input", "keyevent", KEYS["on"])
            package = self.apps[app]
            for category in ("LEANBACK_LAUNCHER", "LAUNCHER"):
                _, out = await self._shell(
                    "monkey", "-p", package, "-c", f"android.intent.category.{category}", "1"
                )
                if "Events injected: 1" in out:
                    return f"已打开{app}"
            log.warning("打开 %s 失败: %s", package, out)
            return f"{app}没打开"

        if action in VOLUME_ACTIONS:
            return await self._set_volume(action, value)

        code, out = await self._shell("input", "keyevent", KEYS[action])
        if code != 0 and action != "off":
            log.warning("按键 %s 失败: %s", action, out)
            return "电视没响应"
        if action in ("on", "off"):
            await asyncio.sleep(self.settle)
            awake = await self._awake()
            if action == "off" and awake is not True:
                # Unreadable right after "off" means the TV took its Wi-Fi down.
                return f"电视已待机。{REMOTE_NEEDED}"
            if awake is None:
                return "已发送，但读不到电视状态"
            if awake != (action == "on"):
                return "按键已发送，但电视状态没变"
            return "电视已打开"
        return "已执行"
