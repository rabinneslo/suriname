# syntax=docker/dockerfile:1
# Simulation worker: builds the synthetic population, seeds PostGIS, runs queued scenarios.

# the day loop in Rust (sim/core), built as a Python wheel
FROM rust:1-slim AS core
RUN apt-get update -qq && apt-get install -y -qq python3-venv >/dev/null && python3 -m venv /v && /v/bin/pip install -q 'maturin>=1.7,<2'
COPY sim/core /src
WORKDIR /src
RUN /v/bin/maturin build --release -o /wheels

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 APP_ROOT=/app DATA_DIR=/data
WORKDIR /app
COPY worker/requirements.txt worker/requirements-dev.txt worker/
# extra_ca: optional build secret for networks behind a TLS-inspecting proxy (see docker-compose.override.example.yml)
RUN --mount=type=secret,id=extra_ca \
    if [ -s /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    pip install -r worker/requirements-dev.txt
COPY --from=core /wheels /wheels
RUN pip install /wheels/*.whl
COPY population population
COPY sim sim
COPY data data
COPY db db
COPY worker worker
WORKDIR /app/worker
VOLUME /data
CMD ["python", "-m", "worker", "serve"]
