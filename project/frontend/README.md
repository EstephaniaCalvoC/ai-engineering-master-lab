# Estimator frontend

A Streamlit chat for the software estimator, with an editable estimate. It talks to the backend over HTTP and needs no provider API keys. It does need the backend's own key, `BACKEND_API_KEY`.

**Don't expose this app beyond your own machine.** It has no login, and it adds the backend key itself, so anyone who can open it can use the backend (SEC-006).

## What this version does

- Streams the replies of `POST /api/v1/estimate/chat`: clarifying questions, or the refined project context.
- When the project context is ready, shows **Generate estimate**. It sends the context to `POST /api/v1/estimate`.
- Shows the result only as an editable **Proposed Estimation**:
  - **Phases and Tasks:** a heading, name field and task table for each phase. **Add phase** adds a phase with one empty row, and the trash icon next to a phase heading deletes that phase and its tasks after you confirm. A new phase with no name and no tasks is left out.
  - **Team:** a table of roles.
  - **Time:** the minimum and maximum weeks, with the total hours and total weeks, recalculated after each edit.

  There is no project summary, because the estimate doesn't include one.
- **Download .md** saves the edited estimate. It is disabled while a field is invalid, and the problems are listed with their table row.
- Keeps everything on screen for the browser session. Reloading the page clears it, including your edits, so download the file first.

The downloaded file holds your edited version, in the same sections. The backend's `estimation` text is not shown. Nothing is saved on the backend. The context is sent in the `transcription` field until the backend renames it (S3-027-B), so the transcription length limits apply to it too.

The backend keeps the conversation and sends all of it to the model. The app sends only the new message: the transcript first, then each answer with the `session_id` from the previous reply. The transcript and your answers together must fit the backend's transcription length limits. When the project context is ready, the input is disabled.

The backend keeps conversations in memory for up to an hour after the last reply. If it restarts or the conversation expires, the app asks you to paste the transcript again.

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

The `Dockerfile` copies only `streamlit_app.py`, `api_client.py` and `estimate.py`. Add any new module or folder to its `COPY` line, or the app will fail when it imports it. Compose sets `API_BASE_URL=http://backend:8002` and passes `BACKEND_API_KEY` to both services.

## Test

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
```
