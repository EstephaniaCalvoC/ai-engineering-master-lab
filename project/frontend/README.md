# Estimator frontend

A Streamlit chat for the software estimator. It talks to the backend over HTTP and needs no provider API keys.

## What this version does

- Streams the replies of `POST /api/v1/estimate/chat`: clarifying questions, or the refined project context.
- Keeps the conversation on screen for the browser session. Reloading the page clears it and starts a new conversation.

The backend keeps the conversation and sends all of it to the model. The app sends only the new message: the transcript first, then each answer with the `session_id` from the previous reply. The transcript and your answers together must fit the backend's transcription length limits. When the project context is ready, the input is disabled.

The backend keeps conversations in memory for up to an hour after the last reply. If it restarts or the conversation expires, the app asks you to paste the transcript again.

Creating the estimate is not part of this version.

## Run

To run both services with Docker Compose (dry run only), see [the project README](../README.md#run-with-docker-compose-dry-run).

To run the frontend alone, start the backend first (see `../backend/README.md`). Then, from this folder:

```bash
uv sync
uv run streamlit run streamlit_app.py
```

The app opens at http://localhost:8501.

The backend URL defaults to `http://localhost:8001`. To change it, copy `.env.example` to `.env` and edit `API_BASE_URL`. A variable set in the shell takes priority over `.env`. The backend's `make dry-run` uses port 8002:

```bash
API_BASE_URL=http://localhost:8002 uv run streamlit run streamlit_app.py
```

### Container

The `Dockerfile` copies only `streamlit_app.py` and `api_client.py`. Add any new module or folder to its `COPY` line, or the app will fail when it imports it. Compose sets `API_BASE_URL=http://backend:8002`.

## Test

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
```
