# S3 Backlog: Streamlit conversational interface

> Superseded by the split backlogs: [s3_config_backlog.md](s3_config_backlog.md), [backend/s3_backend_backlog.md](backend/s3_backend_backlog.md) and [frontend/s3_frontend_backlog.md](frontend/s3_frontend_backlog.md). Kept until they are checked against each other; not updated any more.

**Superseded:** kept for history. The current plan is [s3_config_backlog.md](s3_config_backlog.md) and the two side backlogs. Where this file differs, such as the stateless chat in D5, they win.

Scope: split project with `frontend/` (Streamlit) and `backend/` (FastAPI, renamed from `estimator-cag/`), plus streaming, an editable estimate and clarification questions.
Source: `s3_exercise.txt` (Exercise 3, Conversational Interface Wrapper). Deadline: Monday, November 30.

Items are sorted by priority. IDs use the `S3-` prefix.

## Decisions

- **D1. Layout:** `project/frontend/` (Streamlit) and `project/backend/` (the current `estimator-cag/`, renamed). Each has its own `pyproject.toml`, `.env.example`, README and, later, its own container. The frontend holds no provider API keys.
- **D2. Call path:** the frontend calls the backend over HTTP only. It never imports `app.*`. This replaces the earlier decision to import the service directly. The backend therefore needs a streaming endpoint (S3-004).
- **D3. What gets streamed:** the estimate is structured JSON (AID-007), so the raw stream is JSON text. The stream shows the tokens in the chat, and a final event carries the validated estimate.
- **D4. Editing is not chat:** the estimate is shown as editable fields. Totals are recomputed in the frontend. The edited estimate is exported as JSON. Nothing is saved to the backend in this session.
- **D5. Chat is for questions only:** the model may reply with clarifying questions instead of an estimate. Each round is stateless: the frontend resends the original transcript plus the questions and answers so far. Rounds are capped (default 3, a backend setting). The original transcript is never edited.
- **D6. Fallback while streaming:** switch to the fallback provider only if the main stream fails before its first token. If it fails mid-stream, send an error event instead of mixing two providers' output.
- **D7. Exercise fit:** Level 1 asks for the estimate as an assistant message. The chat keeps a text summary of the estimate, and the editor sits below it. Confirm this reading with your instructor if unsure, since the review checks against the exercise text.
- **D8. Run method:** Docker Compose runs both services, with a Makefile of thin targets over `docker compose` (`make up`, `make down`, `make logs`, `make test`). The compose network lets the frontend reach the backend at `http://backend:8001`, so `API_BASE_URL` is set in the compose file. Only the frontend port is published to the host. Local `uv run` stays available for development.

## P0: Mandatory levels (Level 1 and Level 2), on the split layout

- S3-001: [ ] Split the project. Rename `estimator-cag/` to `backend/` and create `frontend/` with its own `pyproject.toml` (`streamlit`, `httpx`). Do the rename in its own commit, since it is visible in git. Confirm the backend still starts after the rename.
- S3-002: [ ] Backend: add a streaming method to the adapters, for example `stream(system_prompt, user_message) -> AsyncIterator[str]`, in `AnthropicAdapter` and `OpenAIAdapter`. Keep the AID-002 error mapping. Apply the `max_tokens` cut-off check (`stop_reason == "max_tokens"`). Check the SDK docs for the exact calls (Anthropic `messages.stream`, OpenAI `stream=True`).
- S3-003: [ ] Backend: implement the D6 fallback rules in the streaming path.
- S3-004: [ ] Backend: add `POST /api/v1/estimate/stream` as Server-Sent Events. It sends one event per text delta, and a final event with the same fields as `EstimationResponse`. Once the stream has started the HTTP status is already 200, so errors must be sent as an `error` event, not as a status code.
- S3-005: [ ] Backend: confirm the API key still comes from `.env` through `ServiceSettings`, with no literal in the code. Check with a grep over the Python files. Do not open `.env`.
- S3-006: [ ] Frontend: build the chat with `st.chat_message` and `st.chat_input`, and keep the history in `st.session_state` so it survives reruns.
- S3-007: [ ] Frontend: call the backend stream with a synchronous `httpx` client, parse the SSE events, and pass the text deltas to `st.write_stream`. A sync client means no async-to-sync bridge is needed.
- S3-008: [ ] Frontend: read `API_BASE_URL` from `frontend/.env` (this covers FRT-003). Map HTTP errors (422, 429, 502, 503) and the backend `error` event to `st.error` messages, not tracebacks.
- S3-009: [ ] Frontend: confirm no provider key or provider SDK appears in `frontend/`. Check with a grep.
- S3-010: [ ] Check the exercise's P0 verification items: `streamlit run` opens the chat, a pasted transcript gets an estimate, two questions in a row both stay on screen, the reply streams, and the key is read from `.env`.

## P1: Editable estimate and Level 3 (optional)

- S3-011: [ ] Frontend: after the stream ends, show the backend's `estimation` text as an assistant message (D7), then below it an editable estimate. Edit phases, task names and hours, team (role, count, part-time) and duration (min and max weeks), using `st.data_editor` or `st.form`.
- S3-012: [ ] Frontend: recompute phase hours and the total in the frontend, mirroring the backend computed fields. Validate the edits the way the schema does: hours above 0, count at least 1, min weeks not above max weeks. Show the errors next to the field.
- S3-013: [ ] Frontend: export the edited estimate as JSON with `st.download_button`. This is the only "save" in this session.
- S3-014: [x] Backend: add token usage to `LLMResult` (`input_tokens`, `output_tokens`), filled from `response.usage` in both adapters. For streaming, read it from the final message (Anthropic) or `stream_options={"include_usage": True}` (OpenAI). Include it in the final SSE event. This overlaps with MON-003, so keep the names compatible. Done as `llm_calls` in the chat `final` event and `EstimationResponse`, with the same field names as the logs (`tokens_in`, `tokens_out`) instead of `input_tokens` and `output_tokens`.
- S3-015: [ ] Backend: add `GET /api/v1/prompt/active` returning the prompt version, the system prompt text and the example estimations. The frontend sidebar shows the prompt as read-only text and the examples as read-only. Note that this exposes the prompt, so SEC-002 applies before any public exposure.
- S3-016: [x] Frontend: sidebar metrics for the last call: model, input tokens, output tokens and response time (`time.perf_counter()`). Only the last call is shown. Built as the metadata side panel (s3_decisions.md, item 11): it keeps every successful call instead of only the last, adds totals per step, and shows the latency measured by the backend instead of `time.perf_counter()` in the frontend.
- S3-029: [ ] Show the LLM calls of requests that fail completely in the metadata panel: add `llm_calls` to the chat `error` event and to the `/estimate` error responses, including every attempt when both providers fail. Until then the panel's totals can be lower than the real cost.

## P2: Clarification questions and tests

- S3-017: [ ] Backend: add a new prompt version (for example `1.3.0`, per AID-008) that lets the model return either `status: "questions"` with a short list of specific questions, or `status: "estimate"` with the estimate. Use a discriminated union for the response.
- S3-018: [ ] Backend: accept optional `clarifications` (question and answer pairs) and a `round` number in `EstimationRequest`. Send them as a separate block after the original transcript, so the transcript stays unchanged. Reject a round above `MAX_CLARIFICATION_ROUNDS` (new setting, default 3). Apply the length limit to the combined text.
- S3-019: [ ] Frontend: when the reply is `questions`, show them in the chat, take the answers in `st.chat_input`, and resend with the same transcript. Show each answer as a chat message. Stop at the round cap and tell the user.
- S3-020: [ ] Backend tests (no real LLM, so no integration marker): the adapter stream with fake SDK clients, the SSE endpoint with a fake LLM, the usage mapping, the questions/estimate union, and the round cap. Update `tests/helpers/llm.py` if the base class gets a new abstract method.
- S3-021: [ ] Frontend tests: the SSE parsing function, the totals and validation functions from S3-012, and the clarification loop state (round count, stop at the cap).
- S3-022: [ ] Run `uv run ruff check`, `uv run ruff format --check` and `uv run pytest` in both `backend/` and `frontend/`. Record the actual output. If a command fails, report it as is and do not retry it blindly.
- S3-023: [ ] Update both READMEs. Document the compose run path (`make up`, `make down`, `make logs`) as the main way to run the app, and keep the local `uv run` commands for each side (`uv run streamlit run streamlit_app.py` in `frontend/`, `uv run uvicorn ...` in `backend/`) for development. Update each side's `.env.example`.
- S3-026: [ ] Containers and run commands (D8). Add a Dockerfile to each side (the backend uses CIC-002 as its base). Add `docker-compose.yml` at `project/` with two services, `frontend` and `backend`, each with its own `env_file` (the backend's points to `backend/.env`, never copied into the image). Set `API_BASE_URL=http://backend:8001` in the compose file, publish only the frontend port, and add `.dockerignore` files that exclude `.env`. Add a `Makefile` at `project/` with `up`, `down`, `logs` and `test` targets, each a thin wrapper around `docker compose`.

## P3: Containers and links to the main backlog (decide after the live session)

- S3-024: [ ] Publish the images from CI on merge to main (CIC-003). This comes after the compose setup in S3-026 works locally.
- S3-025: [ ] Combine this file with `backlog.md` once exercise 3 is finished. `backlog.md` stays as it is until then. FRT-001 and FRT-004 now match this split. AID-011 (multi-turn chat with conversation IDs) is replaced by the stateless clarification loop in S3-017 to S3-019. FRT-002 is re-scoped to that loop. SEC-002 must be done before the backend is reachable from anywhere other than localhost.
