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

# Non-root user that runs the app. It has a home directory because Streamlit may write to ~/.streamlit.
RUN useradd --system --uid 10001 --create-home app

# Dependencies first, so this layer is cached until the lockfile changes.
# --locked fails the build if uv.lock is out of date with pyproject.toml.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# Application code. The frontend needs no secrets, only API_BASE_URL at run time.
COPY streamlit_app.py api_client.py estimate.py pricing.py metadata.py sessions.py ./

USER app

EXPOSE 8501

# Bind to all interfaces so the port is reachable from outside the container.
# Headless: no browser to open and no first-run email prompt.
CMD ["streamlit", "run", "streamlit_app.py", \
     "--server.address=0.0.0.0", \
     "--server.port=8501", \
     "--server.headless=true", \
     "--browser.gatherUsageStats=false"]
