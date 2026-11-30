# S3 Frontend Backlog: refinement chat, streaming client, editable estimate

Scope: `frontend/` (Streamlit). It calls the backend over HTTP and holds no provider keys.
Config and contract: [../s3_config_backlog.md](../s3_config_backlog.md). Decisions: [../s3_decisions.md](../s3_decisions.md).
Deadline: Monday, November 30.

Items are sorted by priority. IDs stay the same as in the config backlog.

## P0: Chat and streaming (mandatory Levels 1 and 2)

- S3-006-F: [ ] Build the chat with `st.chat_message` and `st.chat_input`, and keep the history in `st.session_state` so it survives reruns.
- S3-007-F: [ ] Call `POST /api/v1/estimate/chat` with a synchronous `httpx` client, parse the SSE events, and pass the `delta` texts to `st.write_stream`. Keep the `status` and `project_context` from the `final` event in `st.session_state`. A sync client means no async-to-sync bridge is needed.
- S3-008-F: [ ] Read `API_BASE_URL` from `frontend/.env` (this covers FRT-003). Map HTTP errors (422, 429, 502, 503) and the `error` event to `st.error` messages, not tracebacks.
- S3-009-F: [ ] Confirm that no provider key or provider SDK appears in `frontend/`. Check with a grep.

## P1: Context, editable estimate and Level 3 (optional)

- S3-011-F: [x] When the `final` event has `status: "context"`, show the refined project context in the chat, with a `Create estimate` button. On click, call `POST /api/v1/estimate` with `project_context` and show a progress indicator (`st.spinner`) until it returns. Then show the backend's `estimation` text as an assistant message (D7), and below it an editable estimate. Edit phases, task names and hours, team (role, count, part-time) and duration (min and max weeks), using `st.data_editor` or `st.form`. Built with a `Generate estimate` button. The `estimation` text is no longer shown: only the editable Proposed Estimation, with one task table per phase an `Add phase` button and a delete button on each phase. Until S3-027-B is done, the context is sent in the `transcription` field.
- S3-012-F: [x] Recompute phase hours and the total in the frontend, mirroring the backend computed fields. Validate the edits the way the schema does: hours above 0, count at least 1, min weeks not above max weeks. Show the errors next to the field. Built with one error list below the fields that names the table row, since `st.data_editor` has no per-cell error message.
- S3-013-F: [x] Export the edited estimate as Markdown (changed from JSON) with `st.download_button`. This is the only "save" in this session.
- Pricing (roles per task, rates, contingency, other costs and capacity) follows [../s3_pricing_plan.md](../s3_pricing_plan.md).
- S3-015-F: [ ] Sidebar (`st.sidebar`): show the system prompt and the examples from `GET /api/v1/prompt/active` as read-only text.
- S3-016-F: [x] Sidebar metrics for the last call of each endpoint: model, input tokens, output tokens (from the chat `final` event and the estimate response) and response time (`time.perf_counter()`). Only the last call of each is shown. Built as the metadata side panel (s3_decisions.md, item 11): it keeps every successful call instead of only the last, adds totals per step, and shows the latency measured by the backend instead of `time.perf_counter()` in the frontend.

## P2: Clarification loop, tests, container

- S3-019-F: [ ] When the `final` event has `status: "questions"`, the questions are already in the chat as streamed text. Keep its `session_id` in `st.session_state`, take the answer in `st.chat_input`, show it as a chat message, and send only `session_id` and `answer`. The loop ends when the status is `context`. On `session_not_found` or `session_closed`, forget the session ID and ask for the transcript again.
- S3-021-F: [ ] Tests: the SSE parsing function, the totals and validation functions from S3-012-F, and the clarification loop state (session ID kept and dropped, stop when the status is `context`).
- S3-022-F: [ ] Run `uv run ruff check`, `uv run ruff format --check` and `uv run pytest` in `frontend/`. Record the actual output. If a command fails, report it as is and do not retry it blindly.
- S3-023-F: [ ] Update the frontend README (local `uv run streamlit run streamlit_app.py`, the `API_BASE_URL` variable) and `frontend/.env.example`.
- S3-026-F: [x] Add a `frontend/Dockerfile` (Python 3.11, uv, non-root user) and a `frontend/.dockerignore` that excludes `.env`, `.venv`, `.pytest_cache` and `__pycache__`.
