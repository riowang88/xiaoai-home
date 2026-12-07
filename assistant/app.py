"""xiaoai-assistant: the stock XiaoAI hears, Claude answers.

The speaker's own pipeline does everything that needs its microphone array
and Xiaomi's tuning: wake word ("小爱同学"), end-of-speech, speech-to-text.
Each final transcript lands in /tmp/mico_aivs_lab/instruction.log on the
speaker; the open-xiaoai client forwards it here as an event. We then

  1. restart the stock assistant's dialog service, which cuts off its own
     answer (open-xiaoai's documented way; ~1-2 s, TTS unavailable meanwhile),
  2. ask Claude, which may call tools: play a song from MusicNest, control
     playback, or hand the command back to the stock assistant (alarms,
     timers, smart-home devices),
  3. speak Claude's answer through the speaker's own TTS.

When a song the user asked for ends, the radio (radio.py) plays a similar
one from MusicNest, and keeps going until told to stop.

One process: the open-xiaoai websocket server (Rust, via pyo3) runs inside
this asyncio loop and is the only link to the speaker.
"""

import asyncio
import json
import logging
import os
import signal

import open_xiaoai_server

from agent import Agent
from speaker import Speaker

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("assistant")

FINAL_TEXT_MIN_CHARS = 1


class Assistant:
    def __init__(self):
        self.loop = None
        self.speaker = Speaker(open_xiaoai_server.run_shell)
        self.agent = Agent(self.speaker)
        self.task = None
        self.handled_dialogs = []

    # -- called from the Rust server's threads: hand off to our loop, fast --

    def on_event(self, raw):
        if self.loop:
            self.loop.call_soon_threadsafe(self._on_event, raw)

    @staticmethod
    def on_input_data(_data):
        """Mic audio. Unused: the stock assistant does the listening."""

    # -- on our loop --

    def _on_event(self, raw):
        try:
            event = json.loads(raw)
        except ValueError:
            return
        if not isinstance(event, dict) or event.get("event") != "instruction":
            return
        data = event.get("data")
        # The client also reports {"data": "NewFile"} when the log rotates.
        if not isinstance(data, dict):
            return
        try:
            line = json.loads(data.get("NewLine") or "")
        except ValueError:
            return
        if not isinstance(line, dict):
            return
        header = line.get("header") or {}
        if (header.get("namespace"), header.get("name")) != ("SpeechRecognizer", "RecognizeResult"):
            return
        payload = line.get("payload") or {}
        if not payload.get("is_final"):
            return
        results = payload.get("results") or [{}]
        text = (results[0].get("text") or "").strip()
        dialog = header.get("dialog_id")
        if len(text) < FINAL_TEXT_MIN_CHARS or dialog in self.handled_dialogs:
            return
        if self.agent.is_echo_of_handover(text):
            return  # our own ask_xiaoai coming back as a transcript
        self.handled_dialogs = (self.handled_dialogs + [dialog])[-20:]
        log.info("听到: %s", text)
        # A new sentence replaces whatever we were still doing.
        if self.task and not self.task.done():
            self.task.cancel()
        self.task = asyncio.create_task(self.handle(text))

    async def handle(self, text):
        # The radio must not start the next song in the middle of an answer.
        with self.agent.radio.hold():
            abort = asyncio.create_task(self.speaker.abort_xiaoai())
            try:
                reply = await self.agent.answer(text)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("回答失败")
                reply = "出了点问题，稍后再试。"
            await abort
            if reply:
                log.info("回答: %s", reply)
                await self.speaker.say(reply)
            await self.agent.after_reply()

    async def run(self):
        self.loop = asyncio.get_running_loop()
        open_xiaoai_server.register_fn("on_event", self.on_event)
        open_xiaoai_server.register_fn("on_input_data", self.on_input_data)
        log.info("等待音箱连接 :4399，模型 %s", self.agent.model)
        await open_xiaoai_server.start_server()


def main():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, loop.stop)
    loop.create_task(Assistant().run())
    loop.run_forever()


if __name__ == "__main__":
    main()
