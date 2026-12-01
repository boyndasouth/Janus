# syntax=docker/dockerfile:1.7
# Build context is the repo root (see docker-compose.yml).
FROM mcr.microsoft.com/playwright/python:v1.65.2-noble

COPY --from=ghcr.io/astral-sh/uv:0.11.33 /uv /uvx /bin/

ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_FROZEN=1 \
    UV_CACHE_DIR=/tmp/uv-cache \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FIXTURES_DIR=/fixtures

WORKDIR /app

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
CMD ["uv", "run", "uvicorn", "curbcut.main:app", "--host", "0.0.0.0", "--port", "8000"]
