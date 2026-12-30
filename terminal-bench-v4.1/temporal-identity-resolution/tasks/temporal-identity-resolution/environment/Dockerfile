FROM python:3.13-slim-bookworm@sha256:00faa2debb87529f9f0764e9491d8ba400a3678976616c3bd7cb193745ac20d1

WORKDIR /app
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
RUN pip install --no-cache-dir --only-binary=:all: \
    ortools==9.14.6206 absl-py==2.3.1 immutabledict==4.2.2 \
    numpy==2.3.5 pandas==2.3.3 protobuf==6.31.1 typing-extensions==4.15.0 \
    python-dateutil==2.9.0.post0 pytz==2025.2 six==1.17.0 tzdata==2025.2
# Install the native Linux x64 release once, not NVM + npm on every trial.
# SHA-512 from @openai/codex@0.180.0-linux-x64's registry integrity field.
RUN python -c "from urllib.request import urlretrieve; urlretrieve('https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-linux-x64.tgz', '/tmp/codex.tgz')" && \
    echo '27834356eb39a264c22bea2737e6bc28551c5e63f675d737141fc53e292b1907c8539789c8c67fe60bb96efa78f7ef696dbbf1d98c0ee950ccaa64fe6ab73242  /tmp/codex.tgz' | sha512sum -c - && \
    mkdir -p /opt/codex && \
    tar -xzf /tmp/codex.tgz -C /opt/codex --strip-components=3 package/vendor/x86_64-unknown-linux-musl && \
    rm /tmp/codex.tgz && \
    ln -s /opt/codex/bin/codex /usr/local/bin/codex && \
    ln -s /opt/codex/codex-path/rg /usr/local/bin/rg && \
    codex --version
RUN pip install --no-cache-dir --only-binary=:all: --no-deps numba==0.62.1 llvmlite==0.45.1
RUN useradd --create-home --shell /bin/bash planner && \
    install -d -o planner -g planner /app/output /app/work
COPY CONTRACT.md MIGRATION.md HEARINGS.md RESERVES.md POOL.md FIELD.md practice.json expected.json field_practice.json /app/
RUN chmod 644 /app/*.md /app/*.json
WORKDIR /app/work
