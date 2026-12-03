# syntax=docker/dockerfile:1.7
# Build context is the repo root (see docker-compose.yml / compose.prod.yml).
# Targets: `prod` (compose.prod.yml: no dev tools, no fixtures) and `dev` (the default, last
# stage: tests, lint and the fixture servers). The base image is multi-arch (amd64 + arm64).
FROM mcr.microsoft.com/playwright/python:v1.65.2-noble AS base

COPY --from=ghcr.io/astral-sh/uv:0.11.33 /uv /uvx /bin/

ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_FROZEN=1 \
    UV_CACHE_DIR=/tmp/uv-cache \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app


# ---- production: runtime dependencies only ------------------------------------------------
FROM base AS prod

COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN --mount=type=cache,target=/tmp/uv-cache \
    uv sync --no-install-project --no-dev

COPY apps/api/janus ./janus
# The venv stays root-owned and read-only for pwuser (chown -R would copy it into a new layer).
RUN --mount=type=cache,target=/tmp/uv-cache \
    uv sync --no-dev \
 && chown -R pwuser:pwuser /app

ENV UV_NO_SYNC=1 \
    PATH=/opt/venv/bin:$PATH
USER pwuser
EXPOSE 8000
# Caddy is the only proxy; client IPs come from X-Forwarded-For via TRUSTED_PROXY_HOPS, so
# uvicorn must not rewrite the peer address itself.
CMD ["uvicorn", "janus.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--workers", "1"]


# ---- development (default target) ---------------------------------------------------------
FROM base AS dev

# Dependencies first (cached layer), then the project itself.
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN --mount=type=cache,target=/tmp/uv-cache \
    uv sync --no-install-project --group dev

COPY apps/api/ ./
COPY fixtures/ /fixtures/
RUN --mount=type=cache,target=/tmp/uv-cache \
    uv sync --group dev \
 && chown -R pwuser:pwuser /opt/venv /app

# The project is installed editable at /app, so the bind-mounted source is used directly.
# Don't re-sync on every `uv run` (that needs network); rebuild the image when deps change.
ENV UV_NO_SYNC=1

# Run as the image's unprivileged user (Chromium sandbox-friendly).
USER pwuser

EXPOSE 8000
CMD ["uv", "run", "uvicorn", "janus.main:app", "--host", "0.0.0.0", "--port", "8000"]
