# TODO

Scope: `estimator-cag/` (FastAPI service, Anthropic/OpenAI, CAG).

Items are sorted by priority, not by area. Priority reflects risk (cost, hangs, wrong results), what other items depend on, and what must exist before the service is exposed. Ticket IDs are stable and keep their area prefix: FDT = Foundations, CIC = CI/CD, SEC = Security and input limits, AID = AI design, FRT = Frontend, MON = Monitoring, TST = Testing, DOC = Documentation.

## P0: Do now (small, low-risk fixes for cost, hangs and bugs)

- FDT-001: [x] Add `ruff` (lint and format) to `estimator-cag/pyproject.toml` as a dev dependency, and fix the violations it reports.
- FDT-002: [x] Add a pytest marker for integration tests and skip them by default, so `uv run pytest` never calls a real LLM.
- FDT-003: [x] Add a dry run mode: a mock LLM adapter (`MAIN_LLM_PROVIDER=mock`) with random replies and simulated errors, and a `make dry-run` command, to try the API and frontend without provider calls.
- SEC-001: [x] Add a maximum length to `transcription` in `app/schemas/estimation.py`. It only has `min_length=100` today, so one request can send an arbitrarily large prompt and cost.
- SEC-004: [x] Set an explicit timeout and `max_tokens` on the OpenAI call. The Anthropic call already has `max_tokens=4096`; the OpenAI call has neither.
- SEC-005: [x] Handle an empty `message.content` from the OpenAI response in `OpenAIAdapter.generate` (`app/services/llm/openai_adapter.py`). It currently returns `None`, which fails the response schema.

## P1: Next (core reliability; other items depend on these)

- AID-001: [x] Add an adapter layer for the LLM providers. Move `_build_client` and `_call_llm` out of `app/services/estimation.py` into `app/services/llm/`, with a common interface such as `generate(system_prompt, user_message) -> LLMResult`, one adapter per provider. Validate `MAIN_LLM_PROVIDER` against the supported values instead of accepting any string.
- AID-002: [x] Implement error handling. Define domain errors (`LLMUnavailable`, `LLMRateLimited`, `LLMInvalidResponse`) and map them to HTTP status codes in the router (502, 503, 429), instead of letting SDK exceptions surface as 500s.
- AID-003: [ ] Implement automatic retries for transient errors (429, 5xx, timeouts) with exponential backoff and jitter. Decide whether to use the SDK's `max_retries` or a wrapper, and log each retry.
- AID-004: [x] Implement fallback. `FALLBACK_LLM_PROVIDER`, `FALLBACK_LLM_MODEL` and `FALLBACK_PROVIDER_API_KEY` are already validated in `app/config/service.py` and documented in the README, but `generate_estimation` never uses them. Switch providers only on provider-level failures, not on invalid input, and record when the fallback was used. Verified with real providers on 2026-11-29 (`docker-compose.real.yml`, `/api/v1/estimate/chat`): in two chat rounds OpenAI `gpt-6-luna` failed with HTTP 403 and Anthropic `claude-haiku-5-5` answered. Both requests returned 200, and the logs showed `llm_fallback_triggered`, `fallback_used=True`, tokens and cost.
- AID-007: [x] Request structured output (JSON with tasks, hours, team and duration) and validate it with a Pydantic model, instead of free text. Keep the current `estimation` text field for compatibility. Structured output makes evals and cost tracking possible.
- AID-012: [ ] Make every LLM call through LiteLLM. Plan and status: `backend/litellm_migration_plan.md`. The adapter, `Router` retries, tracing and cleanup are done, and the integration tests with real providers passed on 2026-12-01. Pending: the verification phase.
- AID-013: [ ] Calculate cost with LiteLLM instead of the price catalog, after AID-012. See the questions to answer first in `backend/litellm_migration_plan.md`. The retry follow-up of that plan belongs to AID-003.
- AID-005: [ ] Add prompt caching for the CAG context. The examples are sent in full on every request. Use Anthropic prompt caching (`cache_control` on the system block) and check the OpenAI caching behavior. Verify that the examples exceed the provider's minimum cacheable prompt length, or caching does nothing. Log cache read and write tokens.
- SEC-002: [x] Add authentication to all `/api/v1` routes (for example an API key header) before the container is exposed anywhere. This covers `/api/v1/estimate`, `/api/v1/estimate/chat` and `/api/v1/prompt/active` once it exists (S3-015-B). `/health` stays open. A single key shared by the frontend and backend protects the service but does not tell clients apart: decide whether chat sessions must be tied to the client that created them, keeping in mind the per-client limits of SEC-003. Add the new key setting to `.env.example` and the README table, and test missing, wrong and valid credentials. Ship together with FRT-005.
- FRT-005: [x] Send the credentials of SEC-002 from `frontend/api_client.py` on every `/api/v1` request. Read the key from an environment variable, add it to the frontend `.env.example` and README, never log or display it, show a clear message when the backend rejects it, and cover this with tests. Ship together with SEC-002, since the chat stops working if only the backend requires authentication.
- SEC-006: [ ] Protect the Streamlit app before it is reachable from anywhere other than localhost. SEC-002 and FRT-005 do not do this: the app adds the backend key itself, so anyone who can open it can use the backend. Require user login or put an access-controlled proxy in front of it, and serve it over TLS. Keep the port bound to `127.0.0.1` until then.
- MON-001: [x] Add logs. `app/config/logger.py` already configures logging, so use it consistently in the router and service layers. Add a request ID to every request, and log provider, model, latency and status. Never log API keys. Log transcriptions, prompts and replies only at `DEBUG` outside production, since they may contain client-confidential data. Done with structlog, including tokens and estimated cost for each LLM call.
- TST-002: [x] Cover the remaining gaps in unit tests: an empty transcription (422), and the error mapping once AID-002 exists. The OpenAI adapter, the unsupported-provider error, and the too-short transcription case are already covered in `tests/unit/`.
- TST-003: [ ] Add tests for retries, fallback selection, and cache-related request construction, using the fake LLM adapter.
- CIC-001: [ ] Create a GitHub Actions workflow that runs on PRs into `main`: `uv sync`, `uv run ruff check`, `uv run ruff format --check`, `uv run pytest`.

## P2: Planned (features and hardening)

- CIC-002: [x] Create the server container: a `Dockerfile` (Python 3.11, uv, non-root user, `uvicorn app.main:app --host 0.0.0.0 --port 8001`) and a `.dockerignore` that excludes `.env`, `.venv`, `.pytest_cache` and `__pycache__`.
- SEC-003: [ ] Add rate limiting per client to protect the LLM budget.
- AID-010: [ ] Add guardrails. On input, reject transcriptions that are not project specs (off-topic text, prompt-injection attempts such as "ignore the system prompt"), and redact PII before the text reaches the provider. On output, validate the estimate against the structured schema and sanity bounds (hours above zero and below a ceiling, required sections present), and retry or return an error when it fails.
- AID-006: [x] Expand the examples in the prompt version files (`app/context/estimation_<version>.json`), adding a new version file for each change. There is one full example, and the second is a commented placeholder (`# ... second example`). Add several examples across project sizes, with consistent estimate formats.
- AID-009: [ ] Add evals to compare price and quality. Build a small golden set of transcriptions with expected ranges (hours within a tolerance, required sections present). Score each model and provider on quality and cost per request.
- AID-008: [x] Version the system prompt (a file with a version identifier) and return or log that version with each estimate.
- MON-003: [ ] Track token usage and estimated cost per request, and expose totals in logs or metrics. Per-call tokens and cost are already logged (MON-001). Totals are pending.
- MON-002: [ ] Add LLM traces. Record a span for each LLM call with model, input and output tokens, latency, retry count and whether the fallback was used. Pick one backend (OpenTelemetry, Langfuse or similar) and document the choice. Arize AX is the backend. Done in code: the app's own `estimate`, `chat_round` and `llm_call` spans (latency, time to first token, retry count, fallback, tokens, cost, `request_id`, chat `session.id`) on top of the FastAPI and OpenInference spans, with full content in every environment. Pending before ticking: check the traces in Arize with the mock (span tree, sessions, content) and with real models (tokens, cache, cost).
- SEC-007: [ ] Before real client data is traced, confirm that it may be sent to Arize, who can see it and how long it is kept. Traces hold full transcriptions and replies in every environment.
- MON-005: [ ] Keep `/health` free of LLM calls. If a readiness check is needed, verify that settings load and the client is built, without spending tokens.
- TST-001: [x] Add integration tests that run the full path (router, service, real provider) behind the integration marker. Run them manually or in a scheduled job, since they cost money.
- FRT-003: [ ] Make the API base URL configurable through an environment variable. Add it to `.env.example` and the README table, as `estimator-cag/CLAUDE.md` requires for new variables.
- FRT-004: [ ] Add `streamlit` as a dependency, document the run command in the README (`uv run streamlit run frontend/app.py`), and include the frontend in ruff and CI.
- FRT-001: [ ] Add a basic Streamlit frontend at `estimator-cag/frontend/app.py`. It calls the API over HTTP rather than importing the service layer, and has a transcription text area with the 100-character minimum, an Estimate button, and a display of the result with provider and model.
- AID-011: [ ] Add chat mode. Let users refine an estimate through a multi-turn conversation: `POST /api/v1/estimation/chat` keeps the message history per conversation ID (in memory first, then a real store). Cap the history length or summarize older turns to stay within the context window, and keep the CAG examples cached across turns.
- FRT-002: [ ] Add a chat page to the Streamlit app once the chat endpoint exists.

## P3: Later (operations polish and monitoring)

- CIC-003: [ ] Build the image in CI after the checks pass, and push it to a registry on merge to the main branch.
- CIC-004: [ ] Add coverage reporting (`pytest-cov`) to CI, with a minimum threshold once the baseline is known.
- MON-004: [ ] Add LLM usage alerts and basic monitoring: error rate, p95 latency, fallback activation rate, and a daily spend threshold.
- DOC-001: [ ] Update the README API section with the error responses and status codes once they are implemented.
- DOC-002: [ ] Update the README tests section with the integration marker and how to run the integration tests.
- DOC-003: [ ] Document the fallback behavior and the retry policy in the README once they are implemented.
