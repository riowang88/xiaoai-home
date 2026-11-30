# 3. Deploy the NAS side

```sh
DEPLOY=/volume1/docker/xiaoai-backend
mkdir -p $DEPLOY/secrets $DEPLOY/server/data $DEPLOY/server/models/sense-voice
cp compose.yml $DEPLOY/
cp server/config.example.yaml $DEPLOY/server/data/.config.yaml
chmod 700 $DEPLOY/secrets
```

Secrets — one value per file, `chmod 600`, never committed:

| File | Content |
|---|---|
| `secrets/anthropic_key` | Claude API key |
| `secrets/musicnest_key` | MusicNest **listener** key (it ends up in play URLs and access logs) |
| `secrets/control_token` | `openssl rand -hex 32`; shared by server and bridge |

Edit `server/data/.config.yaml`:

- `LLM.ClaudeLLM.proxy` — the proxy Claude goes through (only Claude uses it).
- `LLM.ClaudeLLM.model_name` — `claude-opus-5-5` by default; Sonnet/Haiku answer faster.
- `plugins.music_nest.base_url` — MusicNest's **LAN** address. It builds the
  play URL from the host it was called on; `127.0.0.1` would send the speaker
  to itself.

`.env` next to `compose.yml`:

```
IMAGE_TAG=<commit sha from CI>
MUSIC_HOST=<NAS_IP>
WAKE_WORDS=你好小智
```

Then `docker compose pull && docker compose up -d`. First start downloads the
ASR model into `server/models/sense-voice/`.

Check: the bridge log shows `音箱控制接口: 0.0.0.0:4400`, and the server log
shows the LLM as `ClaudeLLM`.
