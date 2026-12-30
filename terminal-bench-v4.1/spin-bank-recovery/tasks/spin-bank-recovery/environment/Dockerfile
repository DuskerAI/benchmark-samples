FROM python:3.13-slim-bookworm@sha256:00faa2debb87529f9f0764e9491d8ba400a3678976616c3bd7cb193745ac20d1

WORKDIR /app
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
# Share the collection's large NumPy/Codex layers across independent releases.
RUN pip install --no-cache-dir --only-binary=:all: numpy==2.3.5

RUN python -c "from urllib.request import urlretrieve; urlretrieve('https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-linux-x64.tgz', '/tmp/codex.tgz')" && \
    echo '27834356eb39a264c22bea2737e6bc28551c5e63f675d737141fc53e292b1907c8539789c8c67fe60bb96efa78f7ef696dbbf1d98c0ee950ccaa64fe6ab73242  /tmp/codex.tgz' | sha512sum -c - && \
    mkdir -p /opt/codex && \
    tar -xzf /tmp/codex.tgz -C /opt/codex --strip-components=3 package/vendor/x86_64-unknown-linux-musl && \
    rm /tmp/codex.tgz && \
    ln -s /opt/codex/bin/codex /usr/local/bin/codex && \
    ln -s /opt/codex/codex-path/rg /usr/local/bin/rg && \
    codex --version

COPY --from=ghcr.io/astral-sh/uv@sha256:95f2aa1fe59274951cfe9b0cbc7972e879ff1004bc8945d130a32eb0dbd85945 /uv /tmp/uv
COPY pyproject.toml uv.lock /opt/deps/
RUN cd /opt/deps && UV_PROJECT_ENVIRONMENT=/usr/local /tmp/uv sync --locked --inexact --no-install-project --no-build --default-index https://pypi.org/simple \
    && rm -rf /tmp/uv /opt/deps /root/.cache/uv
RUN useradd --create-home --shell /bin/bash planner && \
    install -d -o planner -g planner /app/output /app/work
COPY BENCH.md /app/
COPY practice /app/practice
RUN chmod 644 /app/BENCH.md && chmod -R a+rX /app/practice
WORKDIR /app/work
