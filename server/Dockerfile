# xiaozhi-esp32-server plus:
#   - core/providers/llm/claude               Claude through the official anthropic SDK
#   - plugins_func/functions/music_nest.py    play_song / music_control
# Upstream ships no Anthropic SDK; anthropic 2.x brings its own httpx2, so it
# does not touch the httpx==0.28.1 the server pins.
#
# UPSTREAM_IMAGE is pinned by digest in CI (publish.yml); the default only
# serves local builds.
ARG UPSTREAM_IMAGE=ghcr.io/xinnan-tech/xiaozhi-esp32-server:server_latest
FROM ${UPSTREAM_IMAGE}

RUN pip install --no-cache-dir "anthropic==2.14.0"
COPY server/providers/claude /opt/xiaozhi-esp32-server/core/providers/llm/claude
COPY server/plugins/music_nest.py /opt/xiaozhi-esp32-server/plugins_func/functions/music_nest.py
