"""Patch the upstream bridge. Fails the build if upstream moved.

Run from the root of an open-xiaoai checkout.

1. Start control.py next to the bridge (XiaoZhi.run()).
2. Reconnect to the server when there is no connection at all. Upstream's
   heartbeat only reconnects when a ping on an *existing* socket fails, so if
   the first connect fails — the server still loading its ASR model, or
   restarting — the bridge never retries: it hears the wake word and has
   nobody to talk to.
"""

import pathlib
import sys


def patch(path, anchor, replacement, what):
    target = pathlib.Path(path)
    src = target.read_text(encoding="utf-8")
    if src.count(anchor) != 1:
        sys.exit(f"apply_overlay: anchor for {what} not found exactly once in {target}; upstream changed")
    target.write_text(src.replace(anchor, replacement), encoding="utf-8")
    print(f"apply_overlay: {what}")


anchor = "        asyncio.run_coroutine_threadsafe(XiaoAI.init_xiaoai(), self.loop)\n"
patch(
    "examples/xiaozhi/xiaozhi/xiaozhi.py",
    anchor,
    anchor
    + "        from xiaozhi.services.control import start_control_server\n"
    + "        asyncio.run_coroutine_threadsafe(start_control_server(), self.loop)\n",
    "control server hooked into XiaoZhi.run()",
)

anchor = (
    "    async def heartbeat(self):\n"
    "        while True:\n"
)
patch(
    "examples/xiaozhi/xiaozhi/services/protocols/websocket_protocol.py",
    anchor,
    anchor
    + "            if self.websocket is None or not self.connected:\n"
    + "                if await self.connect():\n"
    + "                    print('✅ 已连接小智服务端')\n"
    + "                else:\n"
    + "                    await asyncio.sleep(5)\n"
    + "                    continue\n",
    "heartbeat reconnects when there is no connection",
)

# 3. Cap how long one utterance may run. Upstream waits for VAD silence with
#    no timeout, so a noisy room keeps the server listening forever and the
#    assistant never answers. On timeout, treat it as the end of the sentence.
anchor = (
    "        # 等待说话结束\n"
    "        vad.resume(\"silence\")\n"
    "        step, _ = await self.wait_next_step()\n"
    "        if step != Step.on_silence:\n"
    "            return\n"
)
patch(
    "examples/xiaozhi/xiaozhi/event.py",
    anchor,
    "        # 等待说话结束（最长 MAX_LISTEN_SECONDS 秒）\n"
    "        vad.resume(\"silence\")\n"
    "        step, _ = await self.wait_next_step(\n"
    "            timeout=int(os.environ.get(\"MAX_LISTEN_SECONDS\", \"15\"))\n"
    "        )\n"
    "        if step == \"timeout\":\n"
    "            vad.pause()\n"
    "            print(\"⏱️ 说话超时，按说完处理\")\n"
    "        elif step != Step.on_silence:\n"
    "            return\n",
    "utterance capped at MAX_LISTEN_SECONDS",
)
patch(
    "examples/xiaozhi/xiaozhi/event.py",
    "import asyncio\n",
    "import asyncio\nimport os\n",
    "event.py imports os",
)
