# open-xiaoai xiaozhi bridge, pinned to an upstream commit, plus:
#   - config.py driven by environment variables (own server, wake words)
#   - control.py: authenticated HTTP endpoint the server uses to play music
# Upstream (MIT, archived 2026-04-04) is fetched at build time, not vendored.
#
# Stages follow upstream's examples/xiaozhi/Dockerfile.

ARG OPEN_XIAOAI_COMMIT=bc3396c64e2a435f354eb5cb12a203981f1fe422

FROM python:3.12-slim AS source
ARG OPEN_XIAOAI_COMMIT
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates python3 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git init -q . \
    && git remote add origin https://github.com/idootop/open-xiaoai.git \
    && git fetch -q --depth 1 origin "${OPEN_XIAOAI_COMMIT}" \
    && git checkout -q FETCH_HEAD
COPY bridge/config.py examples/xiaozhi/config.py
COPY bridge/control.py examples/xiaozhi/xiaozhi/services/control.py
COPY bridge/apply_overlay.py /tmp/apply_overlay.py
RUN python3 /tmp/apply_overlay.py

FROM python:3.12-slim AS builder
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl libopus-dev \
    && rm -rf /var/lib/apt/lists/*
ENV CARGO_HOME=/root/.cargo PATH=/root/.cargo/bin:$PATH
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path
COPY --from=ghcr.io/astral-sh/uv:0.7 /uv /uvx /usr/local/bin/
WORKDIR /app
COPY --from=source /src/examples/xiaozhi .
COPY --from=source /src/packages/client-rust ./client-rust
RUN sed -i 's/\.\.\/\.\.\/packages\///g' Cargo.toml
RUN --mount=type=cache,target=/root/.cargo/registry \
    --mount=type=cache,target=/root/.cargo/git \
    cargo build --release
RUN --mount=type=cache,target=/root/.cache/uv \
    uv remove pyaudio && uv sync --locked --no-install-project --no-editable
RUN --mount=type=cache,target=/root/.cache/uv \
    uv run maturin build --release && uv remove maturin

FROM python:3.12-slim
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libopus-dev curl \
    && rm -rf /var/lib/apt/lists/*
ARG TARGETARCH
ENV CLI=true \
    PYTHONUNBUFFERED=1 \
    LD_LIBRARY_PATH=/usr/local/lib:/app/.venv/lib/python3.12/site-packages/onnxruntime/capi
COPY --from=builder /app/.venv /app/.venv
COPY --from=source /src/examples/xiaozhi/main.py /src/examples/xiaozhi/config.py ./
COPY --from=source /src/examples/xiaozhi/xiaozhi ./xiaozhi
# sherpa-onnx links plain `libonnxruntime.so`. Upstream downloaded it from
# github.com/microsoft/onnxruntime releases, which now 404s; the onnxruntime
# 1.23.2 wheel already in the venv ships the same library, so link that.
RUN set -eux; \
    lib=/app/.venv/lib/python3.12/site-packages/onnxruntime/capi/libonnxruntime.so.1.23.2; \
    test -f "$lib"; \
    ln -sf "$lib" /usr/local/lib/libonnxruntime.so.1.23.2; \
    ln -sf libonnxruntime.so.1.23.2 /usr/local/lib/libonnxruntime.so; \
    ldconfig; \
    /app/.venv/bin/python -c "import sherpa_onnx, onnxruntime; print('sherpa', sherpa_onnx.__version__, 'ort', onnxruntime.__version__)"
# 4399: speaker client websocket. 4400: control endpoint (LAN only).
EXPOSE 4399 4400
CMD ["/bin/bash", "-c", "source /app/.venv/bin/activate && python xiaozhi/services/audio/kws/keywords.py && exec python main.py"]
