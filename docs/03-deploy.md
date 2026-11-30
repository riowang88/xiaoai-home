# 3. Deploy the NAS side

```sh
DEPLOY=/volume1/docker/xiaoai-backend
mkdir -p $DEPLOY/secrets
cp compose.yml $DEPLOY/
chmod 700 $DEPLOY/secrets
```

Secrets — one value per file, `chmod 600`, never committed:

| File | Content |
|---|---|
| `secrets/anthropic_key` | Claude API key |
| `secrets/musicnest_key` | MusicNest **listener** key (it ends up in play URLs and access logs) |

`.env` next to `compose.yml`:

```
IMAGE_TAG=<commit sha from CI>
MUSICNEST_URL=http://<NAS_IP>:<MUSICNEST_PORT>
CLAUDE_PROXY=http://<NAS_IP>:<PROXY_PORT>
# CLAUDE_MODEL=claude-opus-5-5   (claude-sonnet-5-5 / claude-haiku-5-5 answer faster)
```

`MUSICNEST_URL` must be the **LAN** address: MusicNest builds the play URL
from the host it was called on, and `127.0.0.1` would send the speaker to
itself. Only that host may be played. `CLAUDE_PROXY` is used for Claude's
requests only, nothing else in the process.

Then `docker compose pull && docker compose up -d`. The log shows
`等待音箱连接 :4399`; once the speaker connects, every sentence it hears is
logged as `听到: …` and the reply as `回答: …`.
