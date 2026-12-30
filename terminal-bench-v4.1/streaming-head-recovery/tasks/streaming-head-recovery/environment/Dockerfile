FROM python:3.13-slim-bookworm@sha256:00faa2debb87529f9f0764e9491d8ba400a3678976616c3bd7cb193745ac20d1

WORKDIR /app
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
RUN pip install --no-cache-dir --only-binary=:all: numpy==2.3.5
# Match the suite's installed Codex release. Check the npm archive before extracting it.
RUN python -c "from urllib.request import urlretrieve; urlretrieve('https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-linux-x64.tgz', '/tmp/codex.tgz')" && \
    echo '27834356eb39a264c22bea2737e6bc28551c5e63f675d737141fc53e292b1907c8539789c8c67fe60bb96efa78f7ef696dbbf1d98c0ee950ccaa64fe6ab73242  /tmp/codex.tgz' | sha512sum -c - && \
    mkdir -p /opt/codex && \
    tar -xzf /tmp/codex.tgz -C /opt/codex --strip-components=3 package/vendor/x86_64-unknown-linux-musl && \
    rm /tmp/codex.tgz && \
    ln -s /opt/codex/bin/codex /usr/local/bin/codex && \
    ln -s /opt/codex/codex-path/rg /usr/local/bin/rg && \
    codex --version
RUN pip install --no-cache-dir --only-binary=:all: scipy==1.16.3
RUN useradd --create-home --shell /bin/bash planner && \
    install -d -o planner -g planner /app/output /app/work
COPY *.md *.json /app/factory/
RUN chmod 755 /app/factory && chmod 644 /app/factory/*
USER planner
RUN python -c "import json, pathlib; p = pathlib.Path('/app/factory'); assert all((p / (f+'.md')).read_text() and json.loads((p / (f+'.json')).read_text())['request']['family'] == f for f in ('duplex','polyphase','attention','volterra'))"
USER root
WORKDIR /app/work
