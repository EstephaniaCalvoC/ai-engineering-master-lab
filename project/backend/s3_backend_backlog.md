# S3 Backend Backlog: refinement chat, estimate, usage, prompt endpoint

Scope: `backend/` (FastAPI, the former `estimator-cag/`).
Config and contract: [../s3_config_backlog.md](../s3_config_backlog.md). Decisions: [../s3_decisions.md](../s3_decisions.md).
Deadline: Monday, November 30.

Items are sorted by priority. IDs stay the same as in the config backlog.

## P0: Refinement chat and estimate (mandatory Levels 1 and 2)

- S3-002-B: [x] Add a streaming method to the adapters, for example `stream(system_prompt, user_message) -> AsyncIterator[str]`, in `AnthropicAdapter` and `OpenAIAdapter` (`app/services/llm/`). Keep the AID-002 error mapping. Apply the `max_tokens` cut-off check (`stop_reason == "max_tokens"`). Check the SDK docs for the exact calls (Anthropic `messages.stream`, OpenAI `stream=True`).
- S3-003-B: [x] Implement the D6 fallback rules in the streaming path: fall back only before the first token.
- S3-004-B: [x] Add `POST /api/v1/estimate/chat` as Server-Sent Events, the refinement chat (D5, D10, and the contract in the config backlog). Buffer the reply until its `STATUS:` line is read, then stream the rest as `delta` events, without the status line. Put `status` and `project_context` (null for questions) in the `final` event. If the status line is missing or is not `questions` or `context`, send an `error` event with code `invalid`. Once the stream has started the HTTP status is already 200, so every failure must be sent as an `error` event.
- S3-005-B: [ ] Confirm the API key still comes from `.env` through `ServiceSettings`, with no literal in the code. Check with a grep over the Python files. Do not open `.env`.
- S3-027-B: [ ] Change `POST /api/v1/estimate` to take `project_context` (the refined context from D9) instead of `transcription`. Keep it non-streaming, with the response shape of `EstimationResponse`, plus `input_tokens` and `output_tokens` (S3-014-B). Apply the length limit to `project_context`. The request schema is in `app/schemas/estimation.py`.

## P1: Usage and prompt endpoint (Level 3 data)

- S3-014-B: [x] Add token usage to `LLMResult` (`input_tokens`, `output_tokens`), filled from `response.usage` in both adapters. For streaming, read it from the final message (Anthropic) or `stream_options={"include_usage": True}` (OpenAI). Include it in the chat `final` event and in `EstimationResponse`. This overlaps with MON-003, so keep the names compatible. Done as `llm_calls` in the chat `final` event and `EstimationResponse`, with the same field names as the logs (`tokens_in`, `tokens_out`) instead of `input_tokens` and `output_tokens`.
- S3-015-B: [ ] Add `GET /api/v1/prompt/active` returning the prompt version, the system prompt text and the example estimations. This exposes the prompt, so SEC-002 applies before any public exposure.

## P2: Refinement prompt, round cap, tests, container

- S3-017-B: [x] Add a refinement prompt as a new prompt version (AID-008), separate from the estimation prompt. It asks for the information the transcript is still missing, given the answers so far. When the information is enough, it writes the refined project context as markdown with headings fixed by the prompt. Its first line is the `STATUS:` line (D10). The estimation prompt keeps its version and receives the refined context as its input.
- S3-018-B: [x] Keep the chat conversation in the backend (D5, D11). The first round takes `transcription`, and later rounds take only `session_id` and `answer`. Send the model the whole conversation as user and assistant turns, so the transcript stays unchanged. Count the rounds in the backend, up to `MAX_CLARIFICATION_ROUNDS` (new setting, default 3). On the last allowed round, tell the model that it must close the loop, and close the session once it has its context. Apply the length limit to the transcript and answers combined.
- S3-020-B: [ ] Tests, with no real LLM and no integration marker: the adapter stream with fake SDK clients, the `STATUS:` line parsing (questions, context, missing, invalid), the chat SSE endpoint with a fake LLM, the estimate endpoint with `project_context`, the usage mapping, and the round cap. Update `tests/helpers/llm.py` if the base class gets a new abstract method.
- S3-022-B: [ ] Run `uv run ruff check`, `uv run ruff format --check` and `uv run pytest` in `backend/`. Record the actual output. If a command fails, report it as is and do not retry it blindly.
- S3-023-B: [ ] Update the backend README (local `uv run uvicorn ...`, the endpoints, the tests) and `backend/.env.example`.
- S3-026-B: [x] Add a `backend/Dockerfile` (Python 3.11, uv, non-root user; the base is CIC-002) and a `backend/.dockerignore` that excludes `.env`, `.venv`, `.pytest_cache` and `__pycache__`.
