# xiaoai-home

A Xiaomi XiaoAI Speaker Pro (LX06) that keeps its own ears and voice but
answers with Claude and plays music from your own server.

```
"小爱同学，…"  ─► stock XiaoAI: wake word, mic array, end of speech, speech-to-text
                     │  final transcript (instruction.log)
                     ▼
              open-xiaoai client ──ws:4399──► xiaoai-assistant (NAS)
                                                ├─ cut off XiaoAI's own answer
                                                ├─ Claude (+ tools)
                                                │    play_song ─► MusicNest ─► speaker's player
                                                │    music_control
                                                │    ask_xiaoai ─► back to the stock assistant
                                                └─ speak the reply with the speaker's own TTS
```

## Why this shape

A first version replaced the ears too: the speaker streamed raw microphone
audio to the NAS, which ran its own wake word, voice activity detection and
speech recognition (open-xiaoai's xiaozhi bridge + xiaozhi-esp32-server). It
heard the wake word and then never noticed the end of a sentence. The raw
mic channel peaks around 40/32768 in a quiet room: the stock assistant
listens through the processed mic array, we were listening to the raw one.
Rebuilding Xiaomi's tuned front end is a project of its own. Here the stock
assistant does the listening and the talking; only the thinking is replaced.

**Trade-off:** speech-to-text and text-to-speech still run on Xiaomi's cloud,
so the speaker stays online and bound to a Xiaomi account. Claude, your
music and your history do not go through Xiaomi.

| Piece | Where | What it is |
|---|---|---|
| `speaker/init.sh` | speaker `/data/init.sh` | masks the factory root key, starts the client |
| `assistant/` | NAS container `xiaoai-assistant` | open-xiaoai's websocket server module (Rust, pinned) + a Claude agent |
| `.github/workflows/publish.yml` | CI | tests, the image, the armv7 speaker client |

## Steps

1. [Flash the speaker](docs/01-flash.md) — back up all flash, patch slot A, keep stock in slot B.
2. [Harden it](docs/02-harden.md) — the stock image carries a root SSH key nobody here owns.
3. [Deploy the NAS side](docs/03-deploy.md).
4. [Point the speaker at it](docs/04-speaker-client.md) — the speaker client is attached to each [release](https://github.com/riowang88/xiaoai-home/releases).

## Known limits

- **A short gap before each answer.** Cutting off the stock assistant
  restarts its dialog service (1–2 s, open-xiaoai's method), and Claude
  thinks meanwhile.
- **Pause is stop.** A URL stream on this firmware reports `status 0` after
  pause and comes back on neither `play`, `resume` nor `toggle`, so
  "继续播放" replays the track from the start.
- **The radio guesses when a song ends.** After a requested song, similar
  ones follow from MusicNest's AI radio (needs it enabled there). The player
  reports no position and a finished song looks like a paused one, so a stop
  within 15 s of the track's length counts as the end; an earlier one waits.
- Alarms, timers, weather and Mi Home devices are handed back to the stock
  assistant (`ask_xiaoai`), which answers them itself.
- The Play Enhanced Edition (L05B/L05C) runs NuttX and cannot take this patch.
