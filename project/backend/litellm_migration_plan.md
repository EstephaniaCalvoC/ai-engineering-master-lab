# LiteLLM migration plan

Date: 2026-11-30
Status: phases 0 to 4 done (2026-12-01). Pending: phase 5. After a review of costs and benefits, the migration continues because the Master's project uses LiteLLM until the end. Behavior changes that come with it are accepted and recorded here.

## Goal

Make every LLM call through LiteLLM, with no change to the API, the environment variables or the behavior of the services.

## Scope

| In this migration (AID-012) | In follow-up tasks |
|---|---|
| One `LiteLLMAdapter` replaces `OpenAIAdapter` and `AnthropicAdapter` | Retry tuning and logging, LiteLLM fallback (D3) |
| Retries move to the LiteLLM `Router`, and tracing to the LiteLLM instrumentor | LiteLLM cost calculation (D4) |
| Tests, dependencies and docs | Prompt caching (AID-005) |

| Stays | Changes |
|---|---|
| Services, routers, schemas, API responses | The two provider adapters and `app/services/llm/factory.py` |
| `LLMAdapter`, domain errors, `MockAdapter` | `app/services/llm/attempts.py`: retry counting |
| `LoggedAdapter`, fallback rules, price catalog | `app/config/tracing.py`: instrumentors |
| Environment variables | Dependencies and SDK-specific tests |

The main risk is behavior that changes without any error: token counts (and so cost), retry counts, duplicate spans or structured output.

## Decisions

| ID | Topic | Decision |
|---|---|---|
| D1 | SDK or Proxy | **SDK**, inside the FastAPI process. There is one app, so a gateway would add a service to secure and run. |
| D2 | Adapter interface | **Keep `LLMAdapter`.** LiteLLM types and exceptions stay inside `LiteLLMAdapter`. |
| D3 | Retries and fallback | **Retries use the LiteLLM `Router` in this migration** (revised after phase 0). Fallback stays in the app. Retry tuning, retry logging and Router fallback are a separate task. |
| D4 | Cost | **Move to LiteLLM in a separate task.** The migration keeps the price catalog. |
| D5 | Tracing | **Use `openinference-instrumentation-litellm`.** It replaces the OpenAI and Anthropic instrumentors. |
| D6 | Anthropic structured output | **Use LiteLLM's `response_format`**, so `app/` doesn't need the Anthropic SDK. Check it with a real call at the end of phase 2. |

Keeping cost out of the migration means that a difference in tokens or cost points to the new adapter. A difference in retries can also come from the `Router`: the known ones are under "Router configuration".

## Behavior to preserve

- `generate()` returns a reply validated against the response model. `stream()` yields plain text.
- Token usage has four counts that don't overlap: input, cache read, cache write and output. Usage is kept when a billed reply is unusable.
- A rate limit raises `LLMRateLimited`. An unusable, refused or cut-off reply raises `LLMInvalidResponse`. Other provider errors, including 400 and 403, raise `LLMUnavailable`.
- Fallback happens only on `LLMRateLimited` and `LLMUnavailable`. A stream falls back only before its first piece.
- `LLM_MAX_RETRIES` is the real limit on retries. Only one layer retries.
- `MAX_OUTPUT_TOKENS` applies to every call, and every call has an explicit timeout.
- Each attempt (one provider's call, with its retries) produces one log event, one `LLMCallRecord` and one `llm_call` span.
- Closing a stream early closes the provider connection.
- API keys are passed explicitly and never logged. Unit tests never read real keys or call real providers.

## Dependency and supply chain

LiteLLM had malicious releases on PyPI: [1.82.7 and 1.82.8](https://docs.litellm.ai/blog/security-update-march-2026) (March 2026) and [1.107.0](https://docs.litellm.ai/blog/security-incident-oct-21-2026) (October 21, 2026). This process holds the provider keys.

- Before choosing a version, read the [follow-up on the October attack](https://docs.litellm.ai/blog/security-incident-oct-21-2026-attack-chain). It had not been reviewed when this plan was written.
- Choose the newest unaffected release that is at least two weeks old and passes the spike. On 2026-11-30 the latest was 1.111.1, uploaded about a day earlier (date taken from a summary of the PyPI page; confirm it).
- Pin it with `==` and commit `uv.lock`, which records file hashes.
- The base package adds dependencies such as `boto3`, `tokenizers` and `huggingface-hub`. Compare the image size before and after.
- Its listed `openai` range (`>=2.20.0,<4.0.0` in 1.111.1) allows the current `openai>=3.55.1`. Confirm this for the chosen version.

## Phases

### Phase 0: Spike

Throwaway code, run against `tests/helpers/fake_provider.py`, so there is no API cost. Each item below is unverified.

| Check | What to find out |
|---|---|
| Structured output | Does each model in `ALLOWED_MODELS` get native JSON schema output, with a schema the provider accepts? LiteLLM may use a forced tool call for models it handles differently. |
| Usage | Do the four token counts match today's, with and without streaming? If `prompt_tokens` includes cached tokens, subtract them, or cost is overstated. |
| Errors | What is raised for 429, 400, 403, 500, timeouts, connection errors, refusals, cut-offs and mid-stream failures? Is the HTTP status still available for the logs? |
| Retries | Which settings control retries for each provider, with and without streaming? With retries off, is exactly one request sent? With a limit of N, are there at most N + 1? Are backoff and `Retry-After` respected? |
| Retry count | Can `retry_count` still be measured? Today it comes from a header added by the provider SDKs. |
| Stream cleanup | Does closing the stream early close the provider connection? |
| Import side effects | Does importing LiteLLM load `.env` or download the model price map? If so, try `LITELLM_MODE=PRODUCTION` and `LITELLM_LOCAL_MODEL_COST_MAP=True`, set before the import. |
| Test endpoint | How can tests point LiteLLM at the fake provider for both providers? |
| Tracing | With the LiteLLM instrumentor, are the span tree, full content and token counts correct, with one provider span per attempt? What setup and import order does it need? |

**Done when:** the results are added to this file and a LiteLLM version is chosen. Stop and review before phase 1 if any behavior above can't be preserved. If `retry_count` can't be measured, decide whether to report it as unknown until the retries task. Never report an unmeasured count as zero.

### Phase 1: Safety net

Write tests that check behavior over HTTP through `LLMAdapter`, using the fake provider. Cover both providers and the list in "Behavior to preserve". Extend the fake with the error cases it lacks. Most current adapter tests replace SDK methods, so they won't survive the migration.

**Done when:** the new tests pass with the **current** adapters.

**Done** (2026-11-30): `tests/unit/services/llm/test_adapter_contract.py`. Fallback rules stay covered by the service tests, and spans by the tracing tests. Behaviors that the current adapters lack are strict `xfail` tests marked `KNOWN_GAP`, which the new adapter must pass:

| Known gap | Providers |
|---|---|
| A reply that doesn't fit the schema loses its usage | Both |
| A cut-off estimate loses its usage | Anthropic |
| A content-filtered estimate loses its usage | OpenAI |
| A stream that ends early counts as complete (expected: `LLMUnavailable`) | Both |
| A non-JSON 200 in `generate` raises an unmapped error (expected: `LLMUnavailable`) | Both |
| A stream with no events, or with no text, is not reported as invalid (expected: `LLMInvalidResponse`, so no fallback and no second paid call) | Both. The no-events case fails an assertion in the Anthropic SDK. |
| No explicit timeout is set | Anthropic |

For phase 2:

- Remove each `xfail` mark as the new adapter passes it.
- Change `set_timeout`, the one setup that depends on the adapter's code.
- `test_other_errors_are_not_retried` expects one request for an OpenAI 403. With the `Router` it is three: give that case its own expectation, with a comment.
- Add a request count for the non-JSON 200, which the `Router` retries.
- Not covered: whether the new retry count survives cancellation.

### Phase 2: Adapter

1. Add the pinned `litellm` dependency.
2. Write `app/services/llm/litellm_adapter.py`. Build the `provider/model` name inside it, so the environment variables and price file don't change.
3. Pass the API key, timeout, output limit and retry limit on every call.
4. Map LiteLLM exceptions to the domain errors, and usage to `TokenUsage`.
5. Switch the factory. Keep `mock` on `MockAdapter`, and keep `provider` as `openai` or `anthropic` in results and logs.
6. Update `attempts.py` according to the spike results.

Retries follow "Router configuration" under "Phase 0 results". Tuning them belongs to the retries task.

Then run the estimate integration tests (user, from their own terminal) to confirm that the real Anthropic API accepts the D6 request. If it doesn't, pass `output_config` built with `anthropic.transform_schema` instead, and keep that dependency.

**Done when:** the phase 1 tests pass with the new adapter, and their behavior assertions are unchanged (only test setup and the documented differences may differ), and the integration tests pass.

**Done.** Implemented on 2026-11-30. The integration tests passed on 2026-12-01 (reported by the user), so the real Anthropic API accepts the D6 request, and the `output_config` fallback is not needed.

- All 16 known gaps are fixed. The phase 1 behavior assertions are unchanged, apart from the two accepted `Router` differences, which have their own tests.
- Test setup changed in `set_timeout`, and the contract tests shorten the `Router` backoff. Tests were added for the retry count after cancellation, for production output, and for import side effects. Coverage that only the old SDK tests had was moved to the contract tests.
- The old adapters and their tests are deleted (from phase 4): they could not work with the new `attempts.py`.
- `app/__init__.py` sets the three LiteLLM variables. `app/config/logger.py` removes LiteLLM's log handlers and holds its loggers at `WARNING`.
- The timeout is 300 s for both providers, per HTTP request.
- `LLMError` has `http_status`, set by the adapter.
- `app/` still imports `openai`, for the base classes of LiteLLM's errors.

**Newly found difference: the `Router` also waits after the last failed retry,** before it raises the error. Measured with a 500: about 1.5 s with a limit of 1, 2.3 s with 2 and 4.3 s with 3. With `Retry-After: 10` and a limit of 1: 10 s. By the source, any `Retry-After` of up to 60 s is waited. A limit of 0 adds no such wait. The provider SDKs raised at once. It delays the fallback and the error the user sees. It is accepted like the other behavior changes, and is a question for the retries task.

### Phase 3: Tracing

1. Add `openinference-instrumentation-litellm`.
2. In `app/config/tracing.py`, replace both instrumentors with it, keeping the full-content settings.
3. Don't also enable a LiteLLM tracing callback, to avoid duplicate spans.
4. Update the tracing tests.

**Done when:** each attempt has one `llm_call` span with one provider span per HTTP request under it, for successful, retried, failed, streamed and cancelled calls.

**Done** (2026-11-30). Both old instrumentors are removed, with their dependencies.

Merge phases 2 and 3 together. The current instrumentors are not expected to trace all LiteLLM calls correctly.

### Phase 4: Cleanup

1. Delete the old adapters, their tests and unused helpers.
2. Remove unused dependencies: both old instrumentors, and `anthropic` if nothing imports it. Remove the direct `openai` dependency if nothing imports it; LiteLLM still installs it.
3. Update `README.md`. Add any new environment variable to `.env.example` and the README table.
4. Add AID-012 and the follow-up tasks to `project/backlog.md`.

**Done when:** no code under `app/` calls a provider SDK. `openai` stays imported, only for its error classes (decided on 2026-12-01): LiteLLM's errors share no base class of their own and mostly subclass these, and LiteLLM installs the package anyway. `LITELLM_EXCEPTION_TYPES` was rejected: it doesn't cover every LiteLLM error class.

**Done** (2026-12-01). The old adapters, their tests, the old instrumentors and `anthropic` are removed, and the docs and backlog are updated. `anthropic` was removed after the integration tests ran; the unit tests pass without it.

### Phase 5: Verification

| Check | Who |
|---|---|
| `uv run ruff check`, `uv run ruff format --check`, `uv run pytest` | Claude |
| Dry run (it uses the mock, so it doesn't exercise LiteLLM) | Claude or user |
| Build the Docker image and compare its size | Claude or user |
| Integration tests for the estimate endpoint, run from your own terminal | User |
| A real chat stream with each provider | User |
| A forced fallback with real providers | User |
| Spans, content, tokens and cache counts in Arize | User |
| Compare the app's token counts and cost with each provider's usage page | User |

**Done when:** every check passes. Then mark AID-012 as done.

### Phase 5 results so far (2026-12-01)

| Check | Result |
|---|---|
| Lint, format, tests | Passed: 538 passed, 2 integration tests skipped |
| Integration tests | Passed, as reported by the user (run before `anthropic` was removed) |
| Docker build | Passed, with `uv sync --locked` |
| Image size | 629 MB to 1.27 GB in `docker image ls`; 133 MB to 297 MB in `docker image inspect`; `.venv` 179 MB to 436 MB. Baseline: commit `1d0f0e2`. |
| Dry run | Passed in the new image with no network: health, estimate, two chat rounds and the simulated failures |
| Extra: real adapter in the new image | With `APP_ENV=production`, no network and a fake provider: estimates and chats worked for both providers, and fallback worked in both. All server output was JSON, nothing went to stderr, and the checked key and content markers did not appear. Tracing started; its export to an unreachable collector failed as expected, and spans were not inspected. |
| Fallback time, fake 500, retry limit 2 | With real backoff, one failing provider call took 3.9 to 5.8 s, streamed or not. Four fallback chats in the container took 4.4 to 6.1 s. A first run took 7.5 s, which was not reproduced or fully explained. |

Pending, by the user: a real chat stream with each provider, a forced real fallback, Arize, and the comparison with the providers' usage pages.

## Phase 0 results

Run on 2026-11-30 with Python 3.11, against a copy of the fake provider extended with failure cases. The spike ran with no network and an empty environment, outside the repository. No real provider was called, so nothing here shows what the real APIs accept.

### Version

**Chosen: `litellm==1.109.1`** (uploaded 2026-11-12) with **`openinference-instrumentation-litellm==0.1.58`** (2026-11-12).

- The [attack follow-up](https://docs.litellm.ai/blog/security-incident-oct-21-2026-attack-chain) traces the attack to a leaked admin key, then stolen GitHub tokens. Only the 1.107.0 release is listed as malicious on PyPI. The pages read don't explicitly clear later releases, don't say whether PyPI wheels are signed or attested, and leave some process fixes unpublished.
- 1.111.1 was uploaded on 2026-11-29 (confirmed in PyPI's JSON). 1.109.2 and 1.110.0 were less than two weeks old. 1.109.x has newer patches (up to 1.109.5) that were too recent. Their changes were not reviewed.
- Pinning `litellm` alone is not enough: a plain `uv add` locked `boto3`, `botocore` and `regex` releases uploaded that same day. To resolve, limit every **new** package with `--exclude-newer-package <name>=2026-11-16T00:00:00Z` (a global `--exclude-newer` fails, because some current pins are newer). Then run `uv lock` again without the options: it keeps the locked versions. uv records the options in `uv.lock`, and with them `uv lock --check`, and so the Docker build's `--locked`, fails. The limits are therefore not enforced later: check upload dates again when upgrading.
- No existing locked version changes. The `openai` range is compatible.
- Wheels only (`--no-build`): the one `.pth` file is from `setuptools`, no malicious file from the incident was found, and installed files match their wheel records.
- The local venv grew from 42 MB to 357 MB (`litellm`: 130 MB). The Docker image comparison is still pending. A warm `import litellm` took about 3.7 s.

### Results

| Check | Result |
|---|---|
| Structured output | All six models get native JSON schema output, with no forced tool call. OpenAI: schema identical to today's. Anthropic: see below. |
| Usage | Matches for both providers: `input = prompt_tokens - cached_tokens - cache_write_tokens`. Streams need `stream_options={"include_usage": True}` for **both**. A failed stream reports no usage. |
| Errors | See below. All observed errors subclass `openai.OpenAIError`. |
| Retries | Not preserved by settings on `acompletion`. The `Router` preserves the limit. See below. |
| Retry count | The SDK header exists only for OpenAI. The `Router` count can be read instead. See below. |
| Stream cleanup | `aclose()` and task cancellation close the connection for both. Without `aclose()` it stays open. |
| Import side effects | By default it calls `load_dotenv` and downloads the price map. Calls also download an Anthropic beta headers config. Set before the import: `LITELLM_MODE=PRODUCTION`, `LITELLM_LOCAL_MODEL_COST_MAP=True`, `LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS=True`. With all three, no external host was looked up. Setting them in code adds no required deployment variable. |
| Test endpoint | `api_base` works. `ANTHROPIC_BASE_URL` and `OPENAI_BASE_URL` (with `/v1`) also work, so tests can keep using them. |
| Tracing | With `LiteLLMInstrumentor`: one `acompletion` span under `llm_call` per request, with content and no API key, for success, failure, stream, early close and cancellation (the last two have status `UNSET`). Token counts match, except that OpenAI spans lack cache write. Instrument before anything binds the function: call `litellm.acompletion`, never `from litellm import acompletion` (that produced no span). |

`gpt-6.2-sol` and `gpt-6.2-astra` are not in the bundled price map. Calls work, but this matters for AID-013.

### Anthropic structured output

With `response_format`, LiteLLM sends `output_format` with a beta header. Today's SDK sends `output_config.format`. LiteLLM also inlines `$defs`, rewords the constraint notes in descriptions, and adds `"type": "string"` to the two `role` fields. No other structural difference was found. Only a real call can show that the API accepts it.

Passing `output_config` through LiteLLM, built with `anthropic.transform_schema`, produced a body identical to today's. It would keep `anthropic` as a dependency imported under `app/`, against the phase 4 goal.

### Errors

| Case | What LiteLLM does | Adapter must |
|---|---|---|
| 429 | `RateLimitError` | Raise `LLMRateLimited` |
| 400, 403, 500, 529, timeout, connection error | Various `openai.OpenAIError` subclasses (OpenAI 403 and 529 are a generic `APIError`) | Raise `LLMUnavailable` |
| Mid-stream error, including a rate limit, or a truncated stream | `MidStreamFallbackError` (differs with the `Router`, see below) | Raise `LLMUnavailable` (today a mid-stream 429 does too) |
| Cut-off | No exception, `finish_reason="length"`, usage present | Raise `LLMInvalidResponse` with usage |
| Refusal in `generate` | OpenAI: `refusal` field. Anthropic: `finish_reason="content_filter"` | Raise `LLMInvalidResponse` with usage |
| Content that doesn't fit the schema | LiteLLM returned truncated JSON without error | Validate with the response model |
| HTTP 200 with a non-JSON body | `generate` raises. A stream ends empty with `finish_reason="stop"` | Decide how to treat an empty stream (today's OpenAI adapter also accepts it) |

`status_code` is made up when there was no HTTP response (500 for a dropped connection, 408 for a timeout), and Anthropic 529 becomes 500. In the cases tried, the real status was on the first exception in the cause/context chain whose `response` has headers.

Current adapters differ from "Behavior to preserve" in these cases, which matters for phase 1:

- A cut-off Anthropic estimate loses its usage (`messages.parse` fails before the stop reason is checked).
- A truncated stream counts as a success for both providers. LiteLLM raises, which is a behavior change for the better.
- A 200 with a non-JSON body escapes as an unmapped `JSONDecodeError` (or `AssertionError` for an Anthropic stream).
- A stream refusal is not an error, with either the current adapters or LiteLLM.

### Retries

| Setup | Observed with a limit of 2 (at most 3 requests) |
|---|---|
| `num_retries`, as installed | Anthropic: **never retries**. LiteLLM's retry helper needs `tenacity`, which it doesn't depend on, and the import error is swallowed. OpenAI retries only through the SDK client, with backoff and `Retry-After`. |
| `max_retries`, as installed | Anthropic: never retries. OpenAI: works when `num_retries` is not passed. |
| `num_retries` with `tenacity` added | **Retries 400 and 403**, waits about 10 ms on a 500, and OpenAI sends **5 requests** on 500 and 429 (two stacked layers). |
| `Router(num_retries=2)`, client `max_retries=0` | At most 3 requests for both, with backoff, and `tenacity` not needed. Waits at least `Retry-After`. 400 is not retried, nor is an Anthropic 403, but an **OpenAI 403 is retried** (today it isn't). Cooldowns were disabled. |
| `num_retries=0, max_retries=0` | Exactly 1 request, for both. |

If neither is passed, OpenAI retries twice by default, so the adapter must always pass both.

### Router configuration

One deployment per adapter, built once: `num_retries=LLM_MAX_RETRIES`, `disable_cooldowns=True`, no fallbacks, **no `retry_policy`**, and `max_retries=0` in `litellm_params`. Checked through the `Router`:

| Check | Result |
|---|---|
| Limit | At most N + 1 requests. A limit of 0 sends one. |
| Retried | 408, 409, 429, 500, 502, 503, 504, 529, timeouts and dropped connections |
| Not retried | 400, 401, 404, 413, 422, and Anthropic 403. Also when one follows a retryable error. |
| Backoff | 0.5 s doubling up to 8 s, plus up to 0.75 s of jitter (from the source). A `Retry-After` of 2 s was respected, and one of 3600 s fell back to backoff. |
| Streams | No retry after the first piece. Early close and cancellation close the connection. |
| Mid-stream errors | `APIConnectionError` or `InternalServerError`, not `MidStreamFallbackError`. Both are `openai.OpenAIError` subclasses. |
| Other | Cut-off, real HTTP status and structured output behave as with `acompletion`. Building Routers adds entries to LiteLLM's global success and failure callback lists. |

Known differences from today, accepted for this migration:

- An **OpenAI 403 is retried**, so fallback starts later (a few seconds with a limit of 2).
- A **200 with a non-JSON body is retried** in `generate`. If the provider billed that request, a retry can bill again.

`retry_policy` was rejected. It stops the 403 retry when the 403 comes first, but then 409 and 502 (and OpenAI 529) are not retried. Also, once the first error is retryable, later 400, 401 and 403 errors are retried too.

**Retry count:** pass a new `metadata={}` dict on each call and read `metadata["attempted_retries"]` afterwards. In the non-streaming status cases and the success and failure sequences tried, it equalled requests minus one. It is not a documented interface, so a test must check it against the requests the fake provider received. If the key is missing, report the count as unknown, never zero. A contract test now covers its value after a cancellation during a retry.

Each HTTP request gets its own provider span (checked for failed `generate` retries). Today the SDK retries inside one span.

## Rollback

Revert the merge. There is no data migration or environment variable rename, so no feature flag is planned. If the spike adds a required variable, revisit this.

## Follow-up tasks

Start these after AID-012 is verified.

### Retry policy and fallback with LiteLLM (AID-003, plus fallback)

The migration already retries with the `Router`. Questions to answer first:

- Can each retry be logged, as AID-003 requires? (Backoff with jitter was observed or read in phase 0.)
- Can the wait after the last failed retry be removed?
- Should the OpenAI 403 and non-JSON retries be stopped, and how?
- Can it keep both fallback rules: none on an invalid reply, and none after the first streamed piece?
- Can each attempt still have its own record and span, with `fallback_used`?
- Do cooldowns, which keep state in memory, behave acceptably with several app instances?

If it can't meet these, keeping that part in the app is a valid result.

### Cost with LiteLLM (AID-013)

Replace the price catalog with `completion_cost()`. Questions to answer first:

- Does every allowed model have correct prices, including cache and long-context rates?
- Where do the prices come from? A downloaded price map can change without a code change. A bundled one changes only when LiteLLM is upgraded.
- Can a price be corrected without redeploying, as the catalog allows today?
- Can the four per-category costs in `LLMCallRecord` still be reported?
- Does an unknown price stay unknown, not zero?

Before switching, compare both calculations on the same usage data. The catalog could remain as an override for models whose LiteLLM prices are missing or wrong.
