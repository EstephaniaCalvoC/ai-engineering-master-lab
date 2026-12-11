# Estimator CAG

Exercise for the second session of the AI Engineer Master at LIDR.

This project shows how to structure an **AI Software Development Estimator** using a layered architecture and **CAG (Cache-Augmented Generation)**.

## What it does

The estimator helps dev teams estimate the cost and time of a software development project from a transcription of the project specs.

Basic flow:

1. The client calls the `/api/v1/estimate` endpoint with the transcription.
2. The router passes the request to the service layer, which calls an LLM with instructions to produce the estimation.
3. The versioned prompt in `app/prompts/estimation/` is loaded at startup. It includes the historical estimates (the examples) that are preloaded into the prompt. This is the CAG part: the context is cached and reused instead of being retrieved per request.
4. The LLM creates the estimation.
5. A service function processes and formats the LLM response.
6. The server responds with the formatted estimation.

## Architecture

The code is split into layers, each with one responsibility:

| Layer | Folder | Responsibility |
|-------|--------|----------------|
| Transport | `app/routers/` | HTTP endpoints. Receives requests and returns responses. |
| Business logic | `app/services/` | Prompt building and response processing. |
| LLM adapters | `app/services/llm/` | A common `generate()` and `stream()` interface. One adapter calls both providers through [LiteLLM](https://docs.litellm.ai/); the other is the mock. |
| Data contracts | `app/schemas/` | Request and response models. |
| Prompts | `app/prompts/` | Versioned Jinja2 prompts (`estimation/<version>/`: `system.j2`, `user.j2`, `examples.j2`), loaded into the prompt for CAG. A released version folder is never edited. |

`app/config/` holds the centralized setup. `server.py` has `ServerSettings` (`APP_ENV`, `LOG_LEVEL`, `HOST`, `PORT`) and `service.py` has `ServiceSettings` (LLM provider, model, and API key settings). Use `get_server_settings()` and `get_service_settings()` to read them. `logger.py` configures structured logging (see [Logging](#logging)), `models.py` lists the allowed models and `pricing.py` reads their prices. `app/middleware/` gives each request an ID. `app/main.py` is the entry point that creates the FastAPI app.

The LLM service supports `anthropic` and `openai` as the main provider. It selects the provider from `MAIN_LLM_PROVIDER`, and settings reject any other value at startup. Both providers use `LiteLLMAdapter` in `app/services/llm/`. It implements `stream(system_prompt, messages)`, which streams the reply to a conversation, and `generate(system_prompt, user_message, response_model)`, which returns an `LLMResult` whose `data` is an instance of `response_model`. LiteLLM types and errors stay inside the adapter, so the service code does not depend on it. The adapter asks for the provider's native structured output through LiteLLM's `response_format`. LiteLLM is used as a library inside the app, not as a proxy. Its version is pinned, because the process holds the provider keys and LiteLLM [has had malicious releases](https://docs.litellm.ai/blog/security-incident-oct-21-2026): before upgrading it, read its security posts and don't take a release that is less than two weeks old. `app/__init__.py` keeps its import from loading `.env` and downloading files. The reply is validated against the Pydantic model in `app/schemas/estimation.py` (`EstimationOutputData`: phases with tasks, hours and a role from a fixed list, a team with one entry per role used, duration in weeks, and a contingency percentage with its reason). The model is not asked for prices. A reply whose team does not match the task roles is invalid. The plain-text `estimation` field is rendered from that structured estimate.

### File structure

```
estimator-cag/
├── app/
│   ├── __init__.py
│   ├── main.py               ← App entry point
│   ├── config/               ← Centralized setup
│   │   ├── __init__.py
│   │   ├── env.py            ← .env path and env var lookup
│   │   ├── server.py         ← ServerSettings
│   │   ├── service.py        ← ServiceSettings
│   │   ├── tracing.py        ← TracingSettings and Arize AX OpenTelemetry setup
│   │   ├── models.py         ← Allowed models per provider
│   │   ├── pricing.py        ← Reads the model price file
│   │   └── logger.py         ← structlog setup and content rules
│   │
│   ├── middleware/           ← request_context.py: request ID and request log
│   ├── observability/        ← spans.py: the app's own trace spans
│   │
│   ├── routers/              ← HTTP endpoints (transport layer)
│   │   ├── __init__.py
│   │   └── estimation.py     ← POST /api/v1/estimate and /estimate/chat
│   │
│   ├── prompts/              ← Versioned Jinja2 prompts for CAG (reference data)
│   │   ├── __init__.py
│   │   ├── loader.py         ← ACTIVE_PROMPT_VERSION, cached load and render functions
│   │   └── estimation/       ← Estimation prompt
│   │       ├── v1/           ← One folder per version, never edited once released
│   │       │   ├── system.j2
│   │       │   ├── user.j2
│   │       │   └── examples.j2
│   │       ├── samples_relevance.md ← Notes on the historical examples
│   │       └── prompt_log.md ← Version history of the prompts
│   │
│   ├── services/             ← Business logic (intelligence layer)
│   │   ├── __init__.py
│   │   ├── estimation.py     ← Prompt building and LLM calls
│   │   ├── refinement.py     ← Refinement chat rounds
│   │   ├── chat_sessions.py  ← In-memory store of the chat conversations
│   │   └── llm/              ← Provider adapters behind one generate() interface
│   │       ├── __init__.py
│   │       ├── base.py       ← LLMAdapter and LLMResult
│   │       ├── factory.py    ← Builds the adapter for a provider name
│   │       ├── logged_adapter.py ← One log event and span per LLM call
│   │       ├── attempts.py   ← Carries the retry count to the logs
│   │       ├── cost.py       ← Cost of a call from its tokens and prices
│   │       ├── litellm_adapter.py ← Both real providers, through LiteLLM
│   │       └── mock_adapter.py   ← Dry run: invented replies, no provider calls
│   │
│   └── schemas/              ← Data contracts (request/response)
│       ├── __init__.py
│       ├── estimation.py
│       ├── chat.py           ← Chat request and events
│       ├── llm_call.py       ← Metadata of one LLM call, used in logs, spans and responses
│       └── refinement_prompt.py  ← RefinementPrompt (version and template)
│
├── config/
│   └── model_prices.json     ← Model prices, mounted into the container
├── postman/                  ← Postman collection for manual calls
│   └── estimate.postman_collection.json
├── tests/
│   ├── conftest.py           ← Shared fixtures (isolated env, main_llm) and the integration opt-in
│   ├── helpers/              ← Shared fakes and adapter factories
│   ├── unit/                 ← Tests with mocked LLMs (run by default), mirrors app/
│   │   ├── config/
│   │   ├── context/
│   │   ├── routers/
│   │   ├── schemas/
│   │   └── services/
│   │       └── llm/
│   └── integration/          ← Tests that call real LLMs (opt-in)
├── .env                      ← Local secrets (git-ignored)
├── .env.example
├── .gitignore
├── .python-version
├── Makefile                  ← `make dry-run`
├── pyproject.toml
└── uv.lock
```

## Setup

Requirements:

- Python 3.11 (see `.python-version`)
- [uv](https://docs.astral.sh/uv/)

```bash
# 1. Create your local env file, then add your provider API key(s) and BACKEND_API_KEY
cp .env.example .env

# 2. Install dependencies
uv sync

# 3. Start the dev server
uv run uvicorn app.main:app --reload --port 8001
```

The server runs at `http://127.0.0.1:8001`. Open `http://127.0.0.1:8001/docs` for the interactive API documentation.

### Dry run (mock LLM)

To try the API or the frontend at no cost, run the server with the mock provider. It needs `make` and no provider API key. `BACKEND_API_KEY` is still required (see [Authentication](#authentication)):

```bash
make dry-run            # or: make dry-run PORT=9000
```

The dry run listens on `http://127.0.0.1:8002`, so it doesn't collide with a normal server on port 8001. The frontend defaults to 8001, so start it with `API_BASE_URL=http://localhost:8002`.

[Docker Compose](../README.md#run-with-docker-compose-dry-run) also runs the backend as a dry run, on port 8002 inside its network.

The command sets `APP_ENV=development`, `MAIN_LLM_PROVIDER=mock`, `MAIN_LLM_MODEL=mock-1`, an empty `FALLBACK_LLM_PROVIDER` and `TRACING_ENABLED=false` (unless you [turn tracing on](#tracing)) for that run only. Your other settings still apply, including the transcription length limits.

Replies are random, follow the real formats and are marked `[MOCK]`. The refinement chat asks questions in the first round and writes the project context after your answer, or at once if the first round is the final one. `provider` is `mock`.

To simulate a failure, include one of these markers in the message you send:

| Marker | `/api/v1/estimate` | `/api/v1/estimate/chat` `error` event |
|--------|--------------------|---------------------------------------|
| `[[mock:rate_limited]]` | `429` | `rate_limited` |
| `[[mock:unavailable]]` | `503` | `unavailable` |
| `[[mock:invalid]]` | `502` | `invalid` |
| `[[mock:mid_stream]]` | No effect | `unavailable`, after part of the reply |

In the chat, only the newest message is checked, so you can make any round fail.

A dry run doesn't test the LiteLLM or provider calls, prompt quality or real response times. The app refuses to start with `mock` when `APP_ENV=production` or when a fallback provider is set.

### Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `APP_ENV` | No | Runtime environment: `development` or `production`. Defaults to `production`, so set `development` for local work. |
| `LOG_LEVEL` | No | Logging level: `DEBUG`, `INFO`, `WARNING`, `ERROR`. Defaults to `INFO`. See [Logging](#logging). |
| `MODEL_PRICES_FILE` | No | Path of the model price file. Defaults to `config/model_prices.json`. See [Models and prices](#models-and-prices). |
| `BACKEND_API_KEY` | Yes | Key that clients send in the `X-API-Key` header (see [Authentication](#authentication)). At least 32 printable ASCII characters, no spaces. |
| `MAIN_LLM_PROVIDER` | Yes | Main LLM provider to use: `anthropic`, `openai` or `mock` (see [Dry run](#dry-run-mock-llm)). |
| `MAIN_LLM_MODEL` | Yes | Main model ID. Must be one of the [allowed models](#models-and-prices) of the provider. |
| `MAIN_PROVIDER_API_KEY` | Unless the provider is `mock` | Name of the environment variable that holds the main provider's API key, such as `ANTHROPIC_API_KEY`. This is the name, not the key. |
| `FALLBACK_LLM_PROVIDER` | No | Fallback LLM provider, used if the main provider fails: `anthropic` or `openai`. Leave empty to disable the fallback. |
| `FALLBACK_LLM_MODEL` | If `FALLBACK_LLM_PROVIDER` is set | Model ID for the fallback provider, from its [allowed models](#models-and-prices). |
| `FALLBACK_PROVIDER_API_KEY` | If `FALLBACK_LLM_PROVIDER` is set | Name of the environment variable that holds the fallback provider's API key, such as `OPENAI_API_KEY`. This is the name, not the key. |
| `ANTHROPIC_API_KEY` | Only if referenced | API key value for Anthropic models. The app reads it through the name in `MAIN_PROVIDER_API_KEY` or `FALLBACK_PROVIDER_API_KEY`. |
| `OPENAI_API_KEY` | Only if referenced | API key value for OpenAI models. The app reads it through the name in `MAIN_PROVIDER_API_KEY` or `FALLBACK_PROVIDER_API_KEY`. |
| `MIN_TRANSCRIPTION_LENGTH` | No | Minimum transcription length in characters. Defaults to `100`. Must not be greater than `MAX_TRANSCRIPTION_LENGTH`. |
| `MAX_TRANSCRIPTION_LENGTH` | No | Maximum transcription length in characters. Limits prompt size and cost. Defaults to `20000`. In the refinement chat, it applies to the transcription and all the user's answers together. |
| `MAX_CLARIFICATION_ROUNDS` | No | Maximum rounds of the refinement chat. In the last round the model must write the project context. Defaults to `3`. |
| `MAX_OUTPUT_TOKENS` | No | Maximum output tokens per LLM reply. Must not be greater than `16000`, since some OpenAI models reject larger values. Defaults to `16000`. |
| `LLM_MAX_RETRIES` | No | Number of automatic retries on transient errors (408, 409, 429, 5xx, timeouts, connection errors), made by the LiteLLM `Router`. It also retries an OpenAI 403, and a non-streaming reply that isn't JSON. After the last failed retry it waits again before raising the error, so a fallback starts later. With a `Retry-After` header of up to 60 s, it waits that long. Defaults to `2`. Set to `0` to disable retries. |
| `REDIS_URL` | No | Redis URL for the exact-match estimate cache, such as `redis://localhost:6379/0` or `rediss://` for TLS. It can hold a password, so keep it in `.env`. Empty (the default) turns the cache off. Must start with `redis://` or `rediss://`. |
| `CACHE_TTL_SECONDS` | No | How long a cached estimate is kept, in seconds. Defaults to `86400` (24 hours). The cache key ignores the model and provider, so this also bounds how long an answer from an old model can be served. Must be greater than `0`. |
| `HOST` | No | Server host. Defaults to `127.0.0.1`. |
| `PORT` | No | Server port. Defaults to `8001`. |
| `TRACING_ENABLED` | No | Enable or disable Arize AX tracing. Defaults to `true`. Tracing is skipped if `ARIZE_SPACE_ID` or `ARIZE_API_KEY` is unset. |
| `ARIZE_SPACE_ID` | Only for tracing | Base64 Arize Space ID for trace export (not the space name). |
| `ARIZE_API_KEY` | Only for tracing | Arize API key for trace export. Never commit `.env`. |
| `ARIZE_PROJECT_NAME` | No | Project name in Arize AX. Defaults to `estimator-cag`. |
| `ARIZE_COLLECTOR_ENDPOINT` | No | Arize OTLP gRPC collector endpoint. Defaults to US (`https://otlp.arize.com/v1`). |

Each provider's API key lives in its own variable. `MAIN_PROVIDER_API_KEY` and `FALLBACK_PROVIDER_API_KEY` hold the name of that variable, so you can change providers without changing code. Never commit `.env`.

### Models and prices

| Provider | Allowed models |
|----------|----------------|
| `anthropic` | `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5` |
| `openai` | `gpt-6-luna`, `gpt-6.2-sol`, `gpt-6.2-astra` |

Settings reject any other model at startup. The mock accepts any name. To add a model, add it to `app/config/models.py`, add its prices, and test it with its adapter.

Prices are in `config/model_prices.json`, in USD per million tokens, with `input`, `cache_read`, `cache_write` and `output` for each model. The optional `long_context` rates replace them for a whole call whose total input, cached tokens included, is more than `above_input_tokens`. Cache writes use Anthropic's 5-minute rate and OpenAI's 30-minute rate. The prices were copied from the [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing) and [OpenAI](https://developers.openai.com/api/docs/pricing) pricing pages on 2026-11-29. They are standard rates, without batch, priority or regional adjustments, so check the provider's invoice for actual spend.

**Changing a price:** edit the file and update `updated_at`. The app reads it again at the next LLM call, with no restart, and logs `model_prices_reloaded`. If the new content is invalid or the file is missing, the app keeps the last valid prices and logs `model_prices_reload_failed`. At startup, an invalid or missing file stops the app. The file must price every allowed model.

**In containers:** the image doesn't include the file. Mount its folder, as Docker Compose does:

```bash
docker run -v "$PWD/config:/app/config:ro" ...
```

Changing it without a redeploy works only where you can edit the mounted folder while the container runs.

### Logging

Logs go to stdout through [structlog](https://www.structlog.org/), Uvicorn's included: readable lines when `APP_ENV=development`, one JSON object per line in production. Collecting and keeping them is up to the platform that runs the app.

**Content rule:** prompts, transcriptions, replies and LLM error messages (which can quote them) are logged only with `APP_ENV=development` and `LOG_LEVEL=DEBUG`. In production they are never logged, even at `DEBUG`. Otherwise, tracebacks show exception types and code locations, without messages. Local variables are never logged. The LiteLLM, `openai` and HTTP library loggers stay at `WARNING` or higher, because their debug logs can include the whole request.

This rule covers logs only. [Traces](#tracing) always hold the full content.

**Request ID:** every response has an `X-Request-ID` header, and the logs of that request carry it as `request_id`. A client can send its own, which must be a UUID in the 36-character form. Any other value, including an empty or repeated header, gets `400` with `detail[].type` set to `invalid_request_id`. A `500` from an unhandled error has no header, but its logs keep the ID.

| Event | Meaning |
|-------|---------|
| `request_completed` | A request ended: `method`, `path`, `status`, `duration_ms`. A stream is logged when it ends, and its `status` is `200` even if the LLM call failed. `/health` is logged at `DEBUG`. |
| `llm_call_completed` | An LLM call succeeded. |
| `llm_call_failed` | The provider returned an error or an unusable reply. Adds `error_type` and `http_status`. |
| `llm_call_cancelled` | The reply wasn't read to the end: the client disconnected, or the app rejected a chat reply (look for `llm_request_failed` with the same `request_id`). |
| `llm_call_content` | Prompt and reply, only when the content rule allows it. |
| `llm_fallback_triggered` | The main provider failed and the fallback is about to be called. |
| `llm_request_failed` | A request ended with an LLM error. |

There is one `llm_call_*` event per call, so a request that uses the fallback has two. Their fields:

| Field | Meaning |
|-------|---------|
| `request_id`, `operation`, `prompt_version` | The request, `estimate` or `chat`, and the system prompt version. |
| `provider`, `model`, `fallback_used` | Who was called. `fallback_used` is `true` for calls to the fallback provider. |
| `tokens_in`, `tokens_cache_read`, `tokens_cache_write`, `tokens_out` | Billed tokens. The three input counts don't overlap. `tokens_out` includes reasoning tokens. |
| `cost_input_usd`, `cost_cache_read_usd`, `cost_cache_write_usd`, `cost_output_usd`, `cost_usd` | Estimated cost of each category, and the total. |
| `latency_ms` | Duration of the call, including retries and their waits. For a stream, it includes the time to deliver it. |
| `time_to_first_token_ms` | Streams only: time until the app got the first piece of text, retries included. |
| `retry_count` | Retries made for this call. Each retry isn't logged on its own yet (AID-003). `null` for the mock, or if the count is unknown. |
| `cache_hit` | The provider read input from its prompt cache. |

Unknown values are `null`, never zero. Usage is unknown for most failed or cancelled calls, even though the provider may bill them, so totals built from these logs can be lower than the invoice. In a dry run, token counts are invented and costs are `null`.

### Tracing

Traces go to [Arize AX](https://arize.com/docs/ax) through OpenTelemetry when `ARIZE_SPACE_ID` and `ARIZE_API_KEY` are set. In this development phase, they hold as much detail as possible.

> **Content:** in every environment, production included, traces hold system prompts, transcriptions, replies and error messages in full. `OPENINFERENCE_HIDE_*` variables don't hide them. `TRACING_ENABLED` defaults to `true`, so **setting the Arize credentials is enough to send client data to Arize**. Set `TRACING_ENABLED=false` to turn tracing off. Before using real client data, confirm that you may send it, who can see it and how long Arize keeps it. API keys are not added to spans.

Use a different `ARIZE_PROJECT_NAME` for development and production, so test data doesn't mix with client data.

A request is one trace:

```
POST /api/v1/estimate            FastAPI
├── fastapi.dependencies         FastAPI
├── fastapi.endpoint             FastAPI
│   └── estimate                 the app
│       └── llm_call             the app, one per provider call
│           └── acompletion      OpenInference, one per HTTP request, retries included
└── fastapi.serialization        FastAPI
```

The chat has a `chat_round` span in place of `estimate`, directly under the HTTP span. Each round is its own trace, and all the spans of a conversation under `chat_round` share its `session.id`. `/health` requests are not traced, so the container healthcheck doesn't bury the other traces. The mock doesn't call LiteLLM, so it has no OpenInference span.

| Span | Kind | Attributes |
|------|------|------------|
| `estimate`, `chat_round` | `CHAIN` | `request_id`, `operation`, `prompt_version`, `environment`, `latency_ms`, `outcome`, `fallback_used`, input and output. `chat_round` adds `round` and `status`. |
| `llm_call` | `CHAIN` | The same request fields, plus the fields of the [`llm_call_*` logs](#logging), with tokens and costs under `app.*` (such as `app.tokens_in` and `app.cost_usd`), and input and output. |
| OpenInference span | `LLM` | Model, content and `llm.token_count.*`. Its prompt count includes cached tokens, unlike `tokens_in`. For OpenAI, it doesn't report cache write tokens. |

Only the OpenInference span uses the `llm.*` token fields, so Arize doesn't count tokens twice. As a result, the cost the app calculates is on `llm_call` and may not appear in Arize's own cost views, which can show Arize's estimate instead. The HTTP span has `request_id`, to find the trace of a log line. Unknown values are left out of spans.

`outcome` is `completed`, `failed` or `cancelled`. Failed spans have an error status and the exception. When the app rejects a chat reply, `chat_round` is `failed` and its `llm_call` is usually `cancelled`.

Spans are sent in the background, so a request doesn't wait for Arize. If Arize can't be reached, export errors are logged, those spans are lost, and shutdown can take several seconds longer.

**Dry run with tracing:** `make dry-run DRY_RUN_TRACING=true` calls no model provider, but **sends what you type to Arize**.

### Arize AX CLI (`ax`)

If you use the Arize AX CLI (`arize-ax-cli`) alongside the Arize agent skills, install it with `arize` pinned below `8.65.0`:

```bash
uv tool install arize-ax-cli --python 3.11 --with "arize<8.65.0" --force
```

`arize-ax-cli==0.39.0` references `Region.US_EAST_1B` at import time, which was removed in `arize==8.65.0` and causes `ax` to fail with `RuntimeError: Failed to load command module 'ax.commands.ai_integrations': US_EAST_1B`. Pinning `arize<8.65.0` resolves `arize==8.64.0` and avoids the error until a compatible `arize-ax-cli` release is published.

## API

### Authentication

Every `/api/v1` route needs the `X-API-Key` header with the value of `BACKEND_API_KEY`. A missing or wrong key gets `401`, with `detail[].type` set to `unauthorized`. `/health`, `/docs` and `/openapi.json` need no key. The server doesn't start without a valid key. To call the API from `/docs`, use its **Authorize** button.

Generate a key with:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

The frontend must use the same value. To change the key, update both and restart both. One shared key protects the service but doesn't tell clients apart, and over plain HTTP it can be intercepted, so use TLS on any untrusted network.

### Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/v1/estimate` | Takes the project transcription (`transcription`, within `MIN_TRANSCRIPTION_LENGTH` and `MAX_TRANSCRIPTION_LENGTH`, by default 100 to 20,000 characters) and returns the estimation as text (`estimation`), the same estimate as structured data (`estimation_output_data`: `phases` with their `tasks` (`name`, `role`, `hours`) and `hours`, `team`, `duration`, `contingency` (`percent`, `reason`), `task_hours`, `contingency_hours` and `total_hours`, which is task hours plus contingency), the provider and model used, the system prompt version (`system_prompt_version`) that produced it, `fallback_used` (`true` when the main provider failed with a rate-limit or availability error and the fallback provider handled the request) and `llm_calls` (see [LLM call metadata](#llm-call-metadata)). |
| `POST` | `/api/v1/estimate/chat` | One round of the refinement chat, as Server-Sent Events (`delta`, then `final` or `error`). The first round takes `{"transcription"}`. The `final` event returns a `session_id`; later rounds take only `{"session_id", "answer"}`. See [Refinement chat](#refinement-chat). |
| `GET` | `/health` | Health check. Returns `200 OK` with `{"status": "healthy"}` when the server is running. |

### Refinement chat

The backend keeps each conversation and sends all of it to the model on every round. The client sends only the new message. The model asks questions until it can write the project context, in at most `MAX_CLARIFICATION_ROUNDS` rounds. The `final` event has `session_id`, `round`, `status` (`questions` or `context`), `project_context`, `model`, `provider`, `fallback_used` and `llm_calls` (see [LLM call metadata](#llm-call-metadata)).

A round is saved only if it succeeds, so after an `error` event the same request can be sent again. A round that cannot start gets an HTTP error whose `detail[].type` is `too_short`, `too_long`, `invalid_round` or `extra_forbidden` (422), `session_not_found` (404), or `session_closed` or `session_busy` (409).

Sessions are kept in memory: they expire one hour after their last successful round, at most 100 are kept, and a restart drops them. Run a single server process; several workers or instances need a shared store. Sessions aren't tied to a client: anyone who has the API key and a `session_id` can continue that conversation. Session IDs are random and hard to guess.

### LLM call metadata

`llm_calls`, in the chat `final` event and in the estimate response, has one entry for each LLM call of the request, in order. There are two when the main provider failed and the fallback answered. Each entry has the values of the call's `llm_call_*` log event:

- `provider`, `model`, `operation`, `prompt_version` and `request_id`.
- `outcome` (`completed`, `failed` or `cancelled`), `error_type` (the error's class name) and `http_status`.
- `latency_ms`, `time_to_first_token_ms` (streamed calls only), `retry_count` and `fallback_used`.
- `tokens_in`, `tokens_cache_read`, `tokens_cache_write`, `tokens_out` and `cache_hit`.
- `cost_input_usd`, `cost_cache_read_usd`, `cost_cache_write_usd`, `cost_output_usd` and `cost_usd`.

`null` means unknown, not zero. The entries never hold prompts, transcriptions, replies or error messages, whatever the logging settings are (`app/schemas/llm_call.py`). They do show the client which models are used and what each call costs.

Calls of a request that fails completely are not returned: the chat `error` event and the HTTP errors have no `llm_calls`. Use the logs or traces to see them.

Example estimate request:

```bash
curl -X POST http://127.0.0.1:8001/api/v1/estimate \
  -H 'Content-Type: application/json' \
  -H "X-API-Key: $BACKEND_API_KEY" \
  -d '{"transcription": "<at least 100 characters describing the project>"}'
```

## Debugging and manual testing

- **VS Code debugger:** the launch configuration `Estimator: debug /estimate` is in the repository's `.vscode/launch.json`. Open the Run and Debug panel, pick that configuration, and press F5. It runs uvicorn on port 8001 with the project's `.venv`, without `--reload`, so breakpoints stay attached.
- **Postman:** import `postman/estimate.postman_collection.json` into Postman. It contains one request, `Estimate project`, which posts a sample transcription to `{{base_url}}/api/v1/estimate`. Set the `api_key` collection variable to your `BACKEND_API_KEY`, and don't save it into the committed file. Change `base_url` to `http://127.0.0.1:8001` if `localhost` doesn't connect.

## Tests

Run the tests with `uv run pytest`. They live in two folders:

- `tests/unit/` runs by default and never calls real LLM APIs. The service tests use a fake adapter, the router tests use FastAPI's `TestClient`, and the adapter contract and tracing tests make real LiteLLM calls to a local fake provider.
- `tests/integration/` calls real LLM APIs and costs money. Its tests are skipped unless you pass `--run-integration`, for example `uv run pytest tests/integration --run-integration`.

## Backlog

Planned work is tracked in [`../backlog.md`](../backlog.md). Items are sorted by priority: P0 (do now), P1 (next), P2 (planned), and P3 (later). Each item has a ticket ID with an area prefix:

| Prefix | Area |
|--------|------|
| `FDT` | Foundations |
| `CIC` | CI/CD |
| `SEC` | Security and input limits |
| `AID` | AI design |
| `FRT` | Frontend |
| `MON` | Monitoring |
| `TST` | Testing |
| `DOC` | Documentation |

Reference the ticket ID in commit messages and pull request descriptions, for example `AID-003: add retries with backoff`.
