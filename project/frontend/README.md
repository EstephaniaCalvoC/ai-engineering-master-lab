# Estimator frontend

A Streamlit chat for the software estimator. It talks to the backend over HTTP and needs no provider API keys.

## What this version does

- Streams the replies of `POST /api/v1/estimate/chat`: clarifying questions, or the refined project context.
- Keeps the conversation on screen for the browser session. Reloading the page clears it and starts a new conversation.

The backend keeps the conversation and sends all of it to the model. The app sends only the new message: the transcript first, then each answer with the `session_id` from the previous reply. The transcript and your answers together must fit the backend's transcription length limits. When the project context is ready, the input is disabled.

The backend keeps conversations in memory for up to an hour after the last reply. If it restarts or the conversation expires, the app asks you to paste the transcript again.

Creating the estimate is not part of this version.

## Run

Start the backend first (see `../backend/README.md`). Then, from this folder:

```bash
uv sync
uv run streamlit run streamlit_app.py
```

The app opens at http://localhost:8501.

The backend URL defaults to `http://localhost:8001`. To change it, copy `.env.example` to `.env` and edit `API_BASE_URL`.

## Test

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
```
