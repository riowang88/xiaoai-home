# xiaoai-home

A Xiaomi XiaoAI Speaker Pro (LX06) that answers with Claude and plays music
from your own server — no Xiaomi account or cloud in the loop.

```
speaker mic ──► open-xiaoai client ──ws:4399──► xiaoai-bridge ──ws──► xiaozhi-server
(LX06, flashed)  (on the speaker)               wake word, VAD        ASR (local)
                                                │                     Claude (via proxy)
                                                │                     TTS
speaker player ◄── ubus player_play_url ◄─ control :4400 ◄── play_song / music_control
      │
      └── fetches the stream from MusicNest (your music server)
```

| Piece | Where | What it is |
|---|---|---|
| `speaker/init.sh` | speaker `/data/init.sh` | replaces the factory root key, starts the client |
| `bridge/` | NAS container `xiaoai-bridge` | [open-xiaoai](https://github.com/idootop/open-xiaoai) xiaozhi bridge, pinned, plus an env-driven config and an authenticated speaker-control port |
| `server/` | NAS container `xiaozhi-server` | [xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server), pinned, plus a Claude LLM provider and the MusicNest music tools |
| `.github/workflows/publish.yml` | CI | tests, both images, and the armv7 speaker client |

## Steps

1. [Flash the speaker](docs/01-flash.md) — back up all flash, write the patch to slot A, keep stock in slot B.
2. [Harden it](docs/02-harden.md) — the stock image carries a root SSH key nobody here owns.
3. [Deploy the NAS side](docs/03-deploy.md) — secrets, config, compose.
4. [Point the speaker at the bridge](docs/04-speaker-client.md) — install the client and `init.sh`.

## Known limits

- **Pause is stop.** A URL stream on this firmware reports `status 0` after
  pause and comes back on neither `play`, `resume` nor `toggle`, so
  "继续播放" replays the track from the start.
- **The wake word runs on the NAS**, not the speaker: this LX06 has 128 MB of
  RAM and upstream's on-device model gets killed. The speaker streams its mic
  to the bridge continuously (about 100 kb/s, LAN only).
- **TTS is EdgeTTS** (Microsoft's cloud) until a local TTS is configured.
- The Play Enhanced Edition (L05B/L05C) runs NuttX and cannot take this patch.
