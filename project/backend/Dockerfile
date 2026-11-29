# syntax=docker/dockerfile:1
FROM python:3.11-slim

# uv pinned to the version used for development, so the lockfile resolves the same way
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /uvx /usr/local/bin/

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Non-root user that runs the server
RUN useradd --system --uid 10001 --no-create-home app

# Dependencies first, so this layer is cached until the lockfile changes.
# --locked fails the build if uv.lock is out of date with pyproject.toml.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# Application code. Secrets are not copied: API keys come from the environment at run time.
COPY app ./app

# The model price file is not copied either, so a price change needs no new image. Mount its
# folder at run time (-v ./config:/app/config:ro); the app doesn't start without it.

USER app

EXPOSE 8001

# Bind to all interfaces so the port is reachable from outside the container
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
