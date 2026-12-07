# xiaoai-assistant: open-xiaoai's websocket server (Rust, pyo3) + our app.
# Only the server module is built from upstream; none of the bridge's wake
# word / VAD / opus stack, because the stock assistant does the listening.

ARG OPEN_XIAOAI_COMMIT=bc3396c64e2a435f354eb5cb12a203981f1fe422

FROM python:3.12-slim AS builder
ARG OPEN_XIAOAI_COMMIT
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential curl git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
ENV CARGO_HOME=/root/.cargo PATH=/root/.cargo/bin:$PATH
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path --profile minimal
RUN pip install --no-cache-dir "maturin>=1.8,<2"
WORKDIR /src
RUN git init -q . \
    && git remote add origin https://github.com/idootop/open-xiaoai.git \
    && git fetch -q --depth 1 origin "${OPEN_XIAOAI_COMMIT}" \
    && git checkout -q FETCH_HEAD
COPY assistant/patch_server.py /tmp/patch_server.py
RUN python3 /tmp/patch_server.py
WORKDIR /src/examples/xiaozhi
RUN --mount=type=cache,target=/root/.cargo/registry \
    --mount=type=cache,target=/root/.cargo/git \
    maturin build --release --out /wheels

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
# adb: the optional TV tool talks to an Android TV over the LAN.
RUN apt-get update && apt-get install -y --no-install-recommends adb \
    && rm -rf /var/lib/apt/lists/* \
    && adb version
COPY --from=builder /wheels /wheels
# --no-deps: the wheel's metadata lists the whole bridge stack, which we do not run.
RUN pip install --no-cache-dir --no-deps /wheels/*.whl \
    && pip install --no-cache-dir "anthropic==2.14.0" "requests==2.32.5" \
    && rm -rf /wheels \
    && python -c "import open_xiaoai_server, anthropic; print('ok')"
COPY assistant/app.py assistant/agent.py assistant/speaker.py assistant/tv.py assistant/radio.py ./
EXPOSE 4399
CMD ["python", "app.py"]
