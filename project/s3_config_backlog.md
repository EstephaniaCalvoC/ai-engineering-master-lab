# S3 Config Backlog: layout, contract, run method

Scope: the cross-cutting parts of Exercise 3: the split into `backend/` and `frontend/`, the interface between them, the Docker Compose run method, and the decisions behind them.
Side backlogs: [backend/s3_backend_backlog.md](backend/s3_backend_backlog.md) and [frontend/s3_frontend_backlog.md](frontend/s3_frontend_backlog.md).
Departures from the exercise text: [s3_decisions.md](s3_decisions.md).
Source: `s3_exercise.txt` (Exercise 3). Deadline: Monday, November 30.

IDs use the `S3-` prefix and stay stable across the three backlogs. A suffix shows which side an item belongs to: `-B` backend, `-F` frontend.

## Decisions

- **D1. Layout:** `project/frontend/` (Streamlit) and `project/backend/` (the former `estimator-cag/`). Each has its own `pyproject.toml`, `.env.example`, README and container. The frontend holds no provider API keys.
- **D2. Call path:** the frontend calls the backend over HTTP only. It never imports `app.*`. The backend exposes the refinement chat as a streaming endpoint (S3-004-B) and the estimate as a JSON endpoint (S3-027-B).
- **D3. What gets streamed:** only the chat. Its reply is prose (clarifying questions, or the refined project context), so the tokens read well as they arrive. The estimate is structured JSON (AID-007) and is not streamed. The frontend shows a progress indicator until it returns, then the editable form.
- **D4. Editing is not chat:** the estimate is shown as editable fields. Totals are recomputed in the frontend. The edited estimate is exported as Markdown. It is not saved to the backend in this session.
- **D5. Chat is the refinement loop, and the backend keeps the conversation:** the model asks clarifying questions for information the transcript is missing. When the information is enough, it closes the loop and returns the refined project context, a markdown document with headings fixed by the prompt. The backend stores each conversation and sends all of it to the model on every round, as user and assistant turns, so the model keeps its context. The client never resends the history: it sends the transcript in the first round, and then only the session ID and the new answer. The backend counts the rounds, which are capped (default 3, a backend setting). In the last round the model must close the loop. The original transcript is never edited.
- **D11. Sessions are in memory:** a session expires one hour after its last successful round, and at most 100 are kept (the longest idle is dropped first). A round is saved only if it succeeds, so the client can retry it. A session closes once it has its context. A restart drops all sessions, and the backend must run as a single process. A shared store is needed before running several workers or instances.
- **D6. Fallback while streaming:** on the chat stream, switch to the fallback provider only if the main stream fails before its first token. If it fails mid-stream, send an `error` event instead of mixing two providers' output. The estimate call is not streamed and uses the existing fallback rule.
- **D7. Exercise fit:** Level 1 asks for the estimate as an assistant message. The app shows only the editable estimate below the chat, not a text copy (see item 4 of the decisions file). Confirm this with your instructor, since the review checks against the exercise text.
- **D8. Run method:** Docker Compose runs both services, with a Makefile of thin targets over `docker compose` (`make up`, `make down`, `make logs`, `make test`). The compose network lets the frontend reach the backend by its service name, so `API_BASE_URL` is set in the compose file. Only the frontend port is published to the host, on `127.0.0.1`. Until authentication and the security items (SEC-002) are done, Compose runs the backend only as a dry run (mock LLM) on port 8002, with no `env_file`. Local `uv run` stays available for development.
- **D9. Two steps, one input:** the estimate is created only when the user presses `Create estimate`, and it is built from the refined project context alone. The chat history does not reach the estimate call, so the estimate has one reviewed input.
- **D10. Status line:** the first line of each chat reply is `STATUS: questions` or `STATUS: context`. The backend reads it and does not send it as text, so the stream never shows JSON.

## Interface contract (proposed, owned by this file)

Both sides build against this. If it changes, update this section first.

- `POST /api/v1/estimate/chat`, Server-Sent Events:
  - Request body, first round: `{ "transcription" }`. Later rounds: `{ "session_id", "answer" }`, where `answer` is the user's new message (S3-018-B). Other fields are rejected.
  - `delta`: `{ "text": "<token text>" }`, one per token after the status line.
  - `final`: `{ "session_id", "round", "status": "questions" | "context", "project_context": "<markdown, or null for questions>", "model", "provider", "fallback_used", "input_tokens", "output_tokens" }`.
  - `error`: `{ "code": "<rate_limited|unavailable|invalid|internal>", "message": "<text>" }`.
- `POST /api/v1/estimate` (JSON, no stream): request body `project_context`, the `project_context` from the chat's `final` event. Response: the `EstimationResponse` fields, plus `input_tokens` and `output_tokens` (S3-027-B). Until S3-027-B is done, the field is still `transcription`, the frontend sends the context in it, and the response has no token counts. Since estimation prompt 2.0.0, `estimation_output_data` has a `role` on each task, one `team` entry per role used, `contingency` (`percent`, `reason`), and the computed `task_hours`, `contingency_hours` and `total_hours` ([s3_pricing_plan.md](s3_pricing_plan.md)). Backend and frontend must be released together.
- `GET /api/v1/prompt/active`: `{ "version", "system_prompt", "examples" }` (S3-015-B).
- A chat round that cannot start is rejected before the stream, with `detail` as a list of `{ "type", "msg" }`: 422 `too_short`, `too_long`, `invalid_round` (wrong mix of fields) or `extra_forbidden` (unknown field); 404 `session_not_found` (unknown or expired); 409 `session_closed` (it already has its context) or `session_busy` (a round is still running).
- Errors before the stream starts use HTTP status codes (422, 429, 502, 503, and 404 and 409 on the chat) on both endpoints. Errors after the stream starts use the `error` event.

## P0: Layout and mandatory levels

- S3-001: [ ] Split the project. `backend/` holds the former `estimator-cag/`, and `frontend/` holds the Streamlit app. Both folders now exist on disk. Confirm that the rename is committed on its own, since git shows it. Confirm the backend still starts after the rename.
- S3-010: [ ] End-to-end check against the exercise's P0 items: `make up` opens the chat in the browser, a pasted transcript starts the refinement chat, the questions stream and two answers in a row both stay on screen, the context is created, `Create estimate` returns an editable estimate, and the key is read from `.env` on the backend only.

## P1: Run method (compose and Makefile)

- S3-026: [ ] Compose and Makefile. Done: `project/docker-compose.yml` with `frontend` and `backend`, as a dry run (D8): `API_BASE_URL=http://backend:8002`, only the frontend port published, on `127.0.0.1`. Also done: `project/Makefile` with `dry-run`, `down` and `logs`. Pending: a `test` target (the images hold no tests, so decide how it runs).
- S3-028: [ ] Switch Compose to a real provider, only after SEC-002, FRT-005 and the other security items (keep the frontend on `127.0.0.1` until SEC-006 is done): add the backend's `env_file` (`backend/.env`), remove the mock settings, and move the backend and `API_BASE_URL` to the real port (8001).
- S3-023: [ ] Document the compose run path in the README (`make up`, `make down`, `make logs`) as the main way to run the app. Keep the local `uv run` commands for development. The per-side README items are S3-023-B and S3-023-F.

## P3: Later

- S3-024: [ ] Publish the images from CI on merge to main (CIC-003). This comes after S3-026 works locally.
- S3-025: [ ] Combine the three S3 backlogs with `backlog.md` once exercise 3 is finished. `backlog.md` stays as it is until then. FRT-001 and FRT-004 match this split. AID-011 is partly covered by the clarification loop (S3-017-B to S3-019-F), which keeps the history per session ID in memory. Its real store and history summarizing are still open. FRT-002 is re-scoped to that loop. SEC-002 must be done before the backend is reachable from anywhere other than localhost.
