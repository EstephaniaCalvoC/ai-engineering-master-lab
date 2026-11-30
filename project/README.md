# Software estimator 
[![CI](https://github.com/EstephaniaCalvoC/ai-engineering-master-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/EstephaniaCalvoC/ai-engineering-master-lab/actions/workflows/ci.yml)

A chat that refines a meeting transcript into a project context, then creates an estimate you can edit, price in US dollars and download as Markdown. It has two parts:

| Folder | Part | Details |
|---|---|---|
| `frontend/` | Streamlit chat | [frontend/README.md](frontend/README.md) |
| `backend/` | FastAPI service | [backend/README.md](backend/README.md) |

## Run with Docker Compose (dry run)

Compose currently runs the app **only as a dry run**. The backend uses a mock LLM: replies are invented and marked `[MOCK]`, no provider is called, and no provider API key or `.env` file is needed. A real provider will be enabled after the remaining security items are done.

The backend requires an API key, which the frontend sends with each request. If your shell has no `BACKEND_API_KEY`, `make` generates one for that run. If you run `docker compose` directly, set the variable first. The key protects the backend only: anyone who can open the frontend can use it, so keep it on `127.0.0.1`.

You need Docker with Compose and `make`. From this folder:

```bash
make dry-run     # build and start in the background, and wait until the services are healthy
make logs        # follow the logs (Ctrl+C stops following, not the app)
make down        # stop and remove the containers
make             # list the commands
```

After `make dry-run`, open http://localhost:8501 and paste a transcript. With the default settings it needs at least 100 characters. Use `docker compose ps` to see the service status.

Run `make dry-run` again after changing the code. A restart of the backend drops the open conversations.

To try the error states, see the failure markers in [Dry run](backend/README.md#dry-run-mock-llm).

## Local testing with real providers

**Calls are billed.** This uses `docker-compose.real.yml`, which reads its settings and keys from `backend/.env` and `frontend/.env`. `BACKEND_API_KEY` must match in both. From this folder:

```bash
make real-up     # build and start in the background, and wait until the backend is healthy
make real-down   # stop and remove the containers (images are kept)
```

The app is at http://localhost:8501 and the backend at http://127.0.0.1:8001. Both are reachable from this machine only; keep it that way. Tracing is on by default: with `ARIZE_SPACE_ID` and `ARIZE_API_KEY` set in `backend/.env`, full prompts, transcriptions and replies are sent to Arize. To turn it off, run `make real-up TRACING_ENABLED=false` (setting it in `backend/.env` has no effect here).

## Network access

These are the dry-run settings.

| Service | Port | Reachable from |
|---|---|---|
| `frontend` | 8501 | This machine only (`127.0.0.1`) |
| `backend` | 8002 | The Compose network only, as `http://backend:8002`. Not published |

Because the backend port isn't published, you can't call the API from your machine (curl, Postman or `/docs`) while it runs in Compose. For that, run the backend locally with `make dry-run` (see below).

## Run without Docker

Both parts need the same `BACKEND_API_KEY`, set in each folder's `.env` file or in both shells. See [Authentication](backend/README.md#authentication).

In one terminal:

```bash
cd backend
make dry-run                   # http://127.0.0.1:8002
```

In another:

```bash
cd frontend
API_BASE_URL=http://localhost:8002 uv run streamlit run streamlit_app.py --server.address=127.0.0.1
```

## Test

Tests run outside Docker. The images don't include them. Run `uv run pytest` in `backend/` and in `frontend/`.
