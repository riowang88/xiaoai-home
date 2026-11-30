"""Bridge configuration, replacing upstream examples/xiaozhi/config.py.

Everything that differs between installs comes from the environment, so the
image never has to be rebuilt for a new wake word or server address.
"""

import os


def _env_list(name, default):
    raw = os.environ.get(name, "")
    items = [x.strip() for x in raw.split(",") if x.strip()]
    return items or default


WAKE_REPLY = os.environ.get("WAKE_REPLY", "我在")
BYE_REPLY = os.environ.get("BYE_REPLY", "")


async def before_wakeup(speaker, text, source):
    """Decide whether this input wakes the assistant.

    - source "kws": our own wake word, detected on the bridge
    - source "xiaoai": the stock assistant heard something (only while the
      speaker can still reach Xiaomi; ignored here)
    """
    if source != "kws":
        return False
    # Music in the room drowns the question, so stop it first. A URL stream
    # cannot be resumed in place; "继续播放" replays it (control.py).
    if await speaker.get_playing(sync=True) == "playing":
        await speaker.set_playing(False)
    if WAKE_REPLY:
        await speaker.play(text=WAKE_REPLY)
    return True


async def after_wakeup(speaker):
    if BYE_REPLY:
        await speaker.play(text=BYE_REPLY)


SERVER = os.environ.get("XIAOZHI_SERVER", "xiaozhi-server")

APP_CONFIG = {
    "wakeup": {
        # Lowercase letters only for English keywords.
        "keywords": _env_list("WAKE_WORDS", ["你好小智"]),
        "timeout": int(os.environ.get("WAKE_TIMEOUT", "20")),
        "before_wakeup": before_wakeup,
        "after_wakeup": after_wakeup,
    },
    "vad": {
        # Silero's own default. Upstream's 0.10 counted room noise as speech
        # and the bridge never saw the end of a sentence.
        "threshold": float(os.environ.get("VAD_THRESHOLD", "0.5")),
        "min_speech_duration": 250,
        "min_silence_duration": int(os.environ.get("VAD_MIN_SILENCE_MS", "500")),
    },
    "xiaozhi": {
        # Our own xiaozhi-esp32-server, never the public tenclass cloud.
        "OTA_URL": os.environ.get("OTA_URL", f"http://{SERVER}:8003/xiaozhi/ota/"),
        "WEBSOCKET_URL": os.environ.get(
            "WEBSOCKET_URL", f"ws://{SERVER}:8000/xiaozhi/v1/"
        ),
        "WEBSOCKET_ACCESS_TOKEN": os.environ.get("WEBSOCKET_ACCESS_TOKEN", ""),
        "VERIFICATION_CODE": "",
        "DEVICE_ID": os.environ.get("DEVICE_ID", ""),
    },
}
