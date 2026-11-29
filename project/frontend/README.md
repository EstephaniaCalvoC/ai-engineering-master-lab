# Estimator frontend

A Streamlit chat for the software estimator. It talks to the backend over HTTP and needs no provider API keys. It does need the backend's own key, `BACKEND_API_KEY`.

**Don't expose this app beyond your own machine.** It has no login, and it adds the backend key itself, so anyone who can open it can use the backend (SEC-006).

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
uv run streamlit run streamlit_app.py --server.address=127.0.0.1
```

The app opens at http://localhost:8501.

### Settings

Copy `.env.example` to `.env` and fill it in. A variable set in the shell takes priority over `.env`.

| Variable | Required | Description |
|----------|----------|-------------|
| `BACKEND_API_KEY` | Yes | The same value as the backend's `BACKEND_API_KEY`. The app sends it in the `X-API-Key` header, and stops with an error if it is missing or invalid. |
| `API_BASE_URL` | No | Backend URL. Defaults to `http://localhost:8001`. |

The backend's `make dry-run` uses port 8002:

```bash
API_BASE_URL=http://localhost:8002 uv run streamlit run streamlit_app.py --server.address=127.0.0.1
```

### Container

The `Dockerfile` copies only `streamlit_app.py` and `api_client.py`. Add any new module or folder to its `COPY` line, or the app will fail when it imports it. Compose sets `API_BASE_URL=http://backend:8002` and passes `BACKEND_API_KEY` to both services.

## Test

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
```
