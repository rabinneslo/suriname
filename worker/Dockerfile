# syntax=docker/dockerfile:1
# Simulation worker: builds the synthetic population, seeds PostGIS, runs queued scenarios.
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 APP_ROOT=/app DATA_DIR=/data
WORKDIR /app
COPY worker/requirements.txt worker/requirements-dev.txt worker/
# extra_ca: optional build secret for networks behind a TLS-inspecting proxy (see docker-compose.override.example.yml)
RUN --mount=type=secret,id=extra_ca \
    if [ -s /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    pip install -r worker/requirements-dev.txt
COPY population population
COPY sim sim
COPY data data
COPY db/init db/init
COPY worker worker
WORKDIR /app/worker
VOLUME /data
CMD ["python", "-m", "worker", "serve"]
