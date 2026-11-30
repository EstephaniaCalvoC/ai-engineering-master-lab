# S3 Decisions: where we depart from the exercise

Date: 2026-11-28
Source: `s3_exercise.txt`. Plan: [s3_config_backlog.md](s3_config_backlog.md), with [backend/s3_backend_backlog.md](backend/s3_backend_backlog.md) and [frontend/s3_frontend_backlog.md](frontend/s3_frontend_backlog.md).

This file lists each place where the build differs from the exercise text, with the reason. Requirements not listed here are kept as written.

## Kept as written

- A Streamlit chat with `st.chat_message` and `st.chat_input`, and history in `st.session_state`.
- The same system prompt as the CAG endpoint, reused from the backend and not copied.
- The API key is not hardcoded. It is read from `.env`.
- Streaming token by token, not all at once. The chat reply streams; see item 5.
- The sidebar shows the system prompt, the injected examples and metrics for the last call (Level 3).
- The exercise's five verification checks.

## Changes

### 1. Location and run command

- **Exercise:** `streamlit_app.py` in the root of the project, run with `streamlit run streamlit_app.py`.
- **We do:** the frontend is in `frontend/`, and the backend is `backend/` (the current `estimator-cag/`, renamed). The app starts from `project/` with `make dry-run`, which runs both services with Docker Compose. For now the backend runs as a dry run on port 8002, with a mock LLM, until authentication and the security items are done. The app is then opened in the browser on Streamlit's default port, 8501. Local `uv run` commands remain for development.
- **Why:** the frontend and backend deploy separately, with their own env files and containers (D1 and D8 in the backlog).
- **Effect:** the verification step still holds. The command is `make dry-run` instead of `streamlit run streamlit_app.py`, and it needs Docker. While Compose is a dry run, replies are invented and no API key is read, so checks that need a real model must use the local run with a real provider.

### 2. Calling the estimation logic

- **Exercise:** "reusing the call logic you already have in the project".
- **We do:** the frontend calls the backend over HTTP and never imports `app.*`. The backend exposes two endpoints: `POST /api/v1/estimate/chat` (SSE, the refinement chat) and `POST /api/v1/estimate` (JSON, the estimate).
- **Why:** the frontend should not hold provider keys or provider SDKs. HTTP is also the path the main backlog already plans (FRT-001).
- **Effect:** the call logic is reused on the backend, not copied. The chat needs the new streaming endpoint.

### 3. API key location

- **Exercise:** the key is read from `.env` or `st.secrets`.
- **We do:** the key is read from `.env` through the backend's `ServiceSettings`. The frontend has no key and does not use `st.secrets`.
- **Why:** the key stays with the one process that calls the provider.
- **Effect:** the requirement is met. The option of `st.secrets` is not used.

### 4. How the estimate is shown

- **Exercise:** the estimate is displayed as an assistant message.
- **We do:** after the user presses `Generate estimate`, the app shows only the editable Proposed Estimation, below the chat. The backend's `estimation` text is not shown, and the estimate is not an assistant message.
- **Why:** showing the same estimate as text and as editable fields repeats it, and the text goes out of date after an edit.
- **Effect:** this does not meet the Level 1 wording literally. The estimate is still shown on the chat page, and the chat replies are still assistant messages.

### 5. Streaming shows prose; the estimate is not streamed

- **Exercise:** the reply is streamed as it is generated.
- **We do:** the chat reply streams as prose: clarifying questions, or the refined project context. Its first line is a status line (`STATUS: questions` or `STATUS: context`), which the backend reads and does not show. The estimate itself is structured JSON (AID-007), so it is not streamed. The user sees a progress indicator while it is created, then the editable form.
- **Why:** the structured estimate has to be complete before it can be validated and processed, and raw JSON in the chat is a poor experience. Text in the chat reads well as it arrives, so the streaming requirement is met where it helps the user.
- **Effect:** the tokens stream in real time in the chat. The estimate waits for its full response, like any non-streamed call.

### 6. Chat is a refinement loop, and the estimate uses only the refined context

- **Exercise:** the user can ask several questions in a row, and the conversation stays on screen. A pasted transcript gets an estimate.
- **We do:** the chat is a refinement conversation. The model asks clarifying questions for information the transcript is missing, and when it has enough, it closes the loop by writing the refined project context. The backend keeps the conversation and sends all of it to the model on each round; the frontend sends only the new message with a session ID (D5). The loop is capped at 3 rounds, counted by the backend. The user reviews the context and presses `Create estimate`. The estimate is built from the refined context alone; the chat history does not reach it (D9).
- **Why:** a refinement chat is a real use of a chat, and it is the way to get a clear context for the estimate. A single reviewed input makes the estimate consistent and auditable, and the transcript itself is never edited.
- **Effect:** the conversation stays on screen, and a transcript gets an estimate after the refinement step, not directly. The chat does not answer free questions about the estimate; it only refines the project context.

### 7. Sidebar data comes from the backend

- **Exercise:** the sidebar shows the active prompt, the injected context and the metrics.
- **We do:** the backend adds `GET /api/v1/prompt/active` and returns the prompt, the examples and the version. The metrics come from the final event of the chat stream and from the estimate response.
- **Why:** the frontend should not read the prompt files or hold the provider's usage data.
- **Effect:** a new endpoint is added. It exposes the prompt, so SEC-002 (authentication) applies before any public use.

### 8. Fallback during streaming

- **Exercise:** not covered.
- **We do:** on the chat stream, switch to the fallback provider only if the main stream fails before its first token. If it fails mid-stream, send an error event (D6). The estimate is a single call and uses the existing fallback rule.
- **Why:** mixing the output of two providers in one reply would make it unreliable.
- **Effect:** a chat stream that fails late shows an error and no reply. An estimate call that fails shows an error and no estimate.

### 9. Additions beyond the exercise

- **Refinement loop and `Create estimate` step** (S3-017 to S3-019, S3-011, S3-027). This is the core of the chat, so it is no longer a cut candidate.
- **Server-side chat sessions** (S3-018, D11). The exercise keeps the history in `st.session_state`. The frontend still does, to show it, but the copy the model receives is kept by the backend. It is held in memory, so a backend restart ends open conversations.
- **Round cap and length limit** for the refinement loop (S3-018). The limit covers the transcript and all the user's answers.
- **Editable estimate and Markdown export** (S3-011 to S3-013). These are not required by the exercise and are the first candidates to cut if the Monday deadline is tight.

### 10. Pricing the estimate

- **Exercise:** not covered.
- **We do:** each task has a role, the model proposes the team and a contingency percentage, and the user sets hourly rates and other costs in US dollars. The frontend calculates the price. See [s3_pricing_plan.md](s3_pricing_plan.md).
- **Why:** an estimate used to quote a project needs a price, and prices are the company's decision, not the model's.
- **Effect:** the estimate's response format changed (prompt 2.0.0), so the backend and frontend must be released together.

### 11. LLM metadata side panel

- **Exercise:** the sidebar shows metrics for the last call (Level 3).
- **We do:** a sidebar that a button shows and hides, with every successful call grouped by step (refinement and estimation) and totals per step.
- **Why:** comparing rounds and seeing what each step costs is more useful than the last call alone.
- **Design choices:**
  - **One record per call.** `LLMCallRecord` feeds the log, the span and the API, so they can't disagree. It lists its fields and rejects others, so content can't get into a response by default.
  - **A list per request.** A fallback means two calls for one reply, and the failed one is worth seeing.
  - **Returned with the reply.** There is no endpoint to fetch metadata later, which would need storage on the server.
  - **Totals never hide gaps.** They add the known values and say how many calls are unknown. An unavailable provider reports no usage, so showing no total at all would hide most totals after a fallback.
  - **One owner for the panel's state.** Streamlit's own collapse control kept the sidebar collapsed after the app's button showed it again. `initial_sidebar_state="locked"` removes that control on desktop. On narrow screens Streamlit keeps its own toggle.
  - **No clicks during a call.** A click reruns a Streamlit script and would interrupt the call, so the button is disabled while one runs.
- **Left for later:** calls of requests that fail completely (S3-029).
