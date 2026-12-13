# Software estimator 
[![CI](https://github.com/EstephaniaCalvoC/ai-engineering-master-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/EstephaniaCalvoC/ai-engineering-master-lab/actions/workflows/ci.yml)

Describe a software project in a form and get an estimate you can edit, price in US dollars and download as Markdown. The backend asks an LLM for the estimate and keeps the answers in a Redis cache, so the same project described again is answered from the cache. It has two parts:

| Folder | Part | Details |
|---|---|---|
| `frontend/` | Streamlit app | [frontend/README.md](frontend/README.md) |
| `backend/` | FastAPI service, with the Redis cache | [backend/README.md](backend/README.md) |

## Session 04 Demo

https://github.com/user-attachments/assets/4af6ec7d-8a7a-4aee-a48f-2473dd6a8a0d


## Run with Docker Compose (dry run)

Compose currently runs the app **only as a dry run**. The backend uses a mock LLM: replies are invented and marked `[MOCK]`, no provider is called, and no provider API key or `.env` file is needed. A real provider will be enabled after the remaining security items are done.

Compose starts three services: `frontend`, `backend` and `redis` (Redis Stack Server, for the cache). Only the frontend publishes a port, and only on `127.0.0.1`. Redis and the backend are reachable from the Compose network alone.

The backend requires an API key, which the frontend sends with each request. If your shell has no `BACKEND_API_KEY`, `make` generates one for that run. If you run `docker compose` directly, set the variable first. The key protects the backend only: anyone who can open the frontend can use it, so keep it on `127.0.0.1`.

You need Docker with Compose and `make`. From this folder:

```bash
make dry-run     # build and start in the background, and wait until the services are healthy
make logs        # follow the logs (Ctrl+C stops following, not the app)
make down        # stop and remove the containers
make             # list the commands
```

After `make dry-run`, open http://localhost:8501, choose **New estimation**, and fill in the form. The description needs at least 20 characters. Use `docker compose ps` to see the service status.

Run `make dry-run` again after changing the code. The cache is kept in memory by Redis, so `make down` empties it.

To try the error states, see the failure markers in the [backend's dry run](backend/README.md#dry-run-mock-llm). They go in the description.

## Local testing with real providers

**Calls are billed.** This uses `docker-compose.real.yml`, which reads its settings and keys from `backend/.env` and `frontend/.env`. `BACKEND_API_KEY` must match in both. It starts the same Redis service as the dry run. From this folder:

```bash
make real-up     # build and start in the background, and wait until the backend is healthy
make real-down   # stop and remove the containers (images are kept)
```

The app is at http://localhost:8501 and the backend at http://127.0.0.1:8001. Both are reachable from this machine only; keep it that way. Tracing is on by default: with `ARIZE_SPACE_ID` and `ARIZE_API_KEY` set in `backend/.env`, full prompts, descriptions and replies are sent to Arize. To turn it off, run `make real-up TRACING_ENABLED=false` (setting it in `backend/.env` has no effect here).

## Network access

These are the dry-run settings.

| Service | Port | Reachable from |
|---|---|---|
| `frontend` | 8501 | This machine only (`127.0.0.1`) |
| `backend` | 8002 | The Compose network only, as `http://backend:8002`. Not published |
| `redis` | 6379 | The Compose network only, as `redis://redis:6379/0`. Not published |

Because the backend port isn't published, you can't call the API from your machine (curl, Postman or `/docs`) while it runs in Compose. For that, run the backend locally with `make dry-run` (see below).

## Run without Docker

Both parts need the same `BACKEND_API_KEY`, set in each folder's `.env` file or in both shells. See [Authentication](backend/README.md#authentication).

The cache is optional here. Leave `REDIS_URL` empty in `backend/.env` and the app runs without it: every request calls the LLM. To run the cache as well, start Redis Stack on this machine (see [Running Redis](backend/README.md#running-redis)) and set `REDIS_URL` to its address.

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

Tests run outside Docker. The images don't include them, and they need no running Redis or provider. Before a change is finished, these must pass in `backend/` and in `frontend/`:

```bash
uv run ruff check
uv run ruff format --check
uv run pytest
```

CI runs the same three commands for each project on every push to a `session_XX` branch.
