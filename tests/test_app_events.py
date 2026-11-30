import asyncio
import json

import app as app_mod


class Recorder(app_mod.Assistant):
    def __init__(self):  # skip Speaker/Agent construction
        self.task = None
        self.handled_dialogs = []
        self.heard = []
        self.agent = type("A", (), {"is_echo_of_handover": staticmethod(lambda t: False)})()

    async def handle(self, text):
        self.heard.append(text)


def line(name="RecognizeResult", final=True, text="今天星期几", dialog="d1"):
    return json.dumps({
        "event": "instruction",
        "data": {"NewLine": json.dumps({
            "header": {"dialog_id": dialog, "name": name, "namespace": "SpeechRecognizer"},
            "payload": {"is_final": final, "results": [{"text": text}]},
        }, ensure_ascii=False)},
    }, ensure_ascii=False)


def feed(*raws):
    a = Recorder()

    async def run():
        for raw in raws:
            a._on_event(raw)
        await asyncio.sleep(0)

    asyncio.run(run())
    return a.heard


def test_final_transcript_is_handled_once_per_dialog():
    assert feed(line(final=False, text="今天"), line(), line()) == ["今天星期几"]


def test_log_rotation_and_junk_are_ignored():
    rotated = json.dumps({"id": "x", "event": "instruction", "data": "NewFile"})
    assert feed(rotated, "not json", json.dumps([1, 2]), line(name="StopCapture")) == []
