# syntax=docker/dockerfile:1.7
#
# entrepataseturnos/entrepataseturnos-agent
#
# Multi-stage build (research.md R1, R2, R4):
#   builder: uv resolves the locked dependencies into /app/.venv
#   runtime: slim Python + the venv only; non-root; no build tools, no source tree, no secrets
#
# SECURITY: never add ARG/ENV for API keys. Secrets are supplied at run time only:
#   docker run --env-file .env ...
# The build context is an allowlist (.dockerignore), so .env* files never reach the build.
#
# Base images are pinned by digest. To update, resolve new digests with:
#   docker buildx imagetools inspect <image:tag>

ARG UV_IMAGE=ghcr.io/astral-sh/uv:python3.12-bookworm-slim@sha256:e5b65587bce7de595f299855d7385fe7fca39b8a74baa261ba1b7147afa78e58
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# ---------------------------------------------------------------- builder
FROM ${UV_IMAGE} AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /src

# Dependencies first, for layer caching.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Then the project itself, installed as a regular (non-editable) package.
COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime

ARG VERSION=0.0.0
ARG REVISION=unknown
ARG CREATED=unknown

LABEL org.opencontainers.image.title="entrepataseturnos-agent" \
      org.opencontainers.image.description="Entre Patas e Turnos agent" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.source="https://github.com/entrePatasETurnos/entrePatasETurnosAgent"

# Apply Debian security updates published after the base image was built, so the image
# passes the "no fixable CRITICAL/HIGH" gate (FR-010). Lists are removed afterwards.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 agent \
 && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin agent

# Owned by root and not writable by the agent user: the code cannot be modified at run time.
COPY --from=builder --chown=root:root /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
USER 10001:10001
STOPSIGNAL SIGTERM
# Health endpoint: GET /healthz (200 when READY, 503 otherwise). Port set by AGENT_PORT.
EXPOSE 8000

ENTRYPOINT ["python", "-m", "entrepataseturnos_agent"]
