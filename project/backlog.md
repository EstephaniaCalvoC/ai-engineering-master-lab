# Session 04 backlog: from chat to product interface

Source: [s4_exercise.txt](../s4_exercise.txt), adapted to the code from session 03. Deadline: Sunday, December 13.

IDs ending in `-B` are backend, `-F` frontend, `-I` infrastructure and docs.

## Target flow

1. The user opens the app and sees a home page with a "New estimation" button.
2. The button leads to the project data form.
3. On submit, the frontend sends the form data to `POST /api/v1/estimate`.
4. The backend validates the request.
5. If it is valid, the backend looks it up in the exact-match cache. On a hit, it returns the cached estimate.
6. On a miss, it calls the LLM, stores the response in the cache and returns it.
7. The frontend renders the estimate.
8. The side panel shows the metadata of the estimation, including its source (`llm` or `cache`).

## Open decisions (settle before coding)

Each has a proposal. Tick it once decided, and write the choice if it differs.

- [x] **D1. `output_format` with structured output.** Decided:
  - The structured output does not change with the format. The frontend builds the line items and the phases table from `phases`.
  - The response gets an `output_format` field (`OutputFormat` enum), set by the backend from the request, never by the LLM.
  - `estimation` becomes a real narrative: rewritten in code as sentences built from the structured data.
  - The prompt templates and the cache key ignore `output_format`, so one LLM call serves all three formats.
  - **Deviation from the exercise:** `system.j2` has no `output_format` block, and the keyword test is replaced by one that checks the rendered prompt is the same for every format.
  - The line-item and narrative views sit above the editor, which always holds the full data, so editing, pricing and download work in every format.
- [x] **D2. Assumptions per phase.** Decided: add `assumptions: list[str]` to `Phase`. This is the one change to the structured output of each phase. The model is always asked for them (D11).
- [x] **D3. Response field name.** Decided: keep `system_prompt_version`. **Deviation from the exercise**, which names it `prompt_version`; its value is `"v1"`.
- [x] **D4. Description length.** Decided: 20 to 2000 characters, as `Field` limits. `transcription` is renamed to `description`, and the two length settings are removed.
- [x] **D5. Which prompt versions to migrate.** Decided: migrate only 2.0.0, the one in use, as `v1/`. Delete the other versions (they stay in git history) and keep the log.
- [x] **D6. Cache key.** Decided: the key has `description`, `project_type`, the prompt version and a hash of the response schema. `output_format` (D1) and `detail_level` (D11) are not in it. The main provider and model are **not** in it either, so after a model change, old answers are served until the TTL ends or the cache is cleared.
- [x] **D7. Exact match with RedisVL.** Decided: a hash key with GET and SET with TTL, through the Redis client that RedisVL installs. RedisVL's `SemanticCache` is used only for the optional semantic cache (S4-O1-B).
- [x] **D8. Fallback responses.** Decided: fallback responses are stored in the cache, like any LLM response. Errors and invalid replies are still not cached. **Changed from the first decision**, which kept fallback responses out of the cache.
  - Consequence, accepted: a cache hit returns the model and provider of the answer, so for a fallback answer they are the fallback's, and `fallback_used` is `false` because the hit made no provider calls. Until the TTL ends, identical requests keep getting the fallback's answer even after the main provider recovers.
- [x] **D9. Streaming code.** Decided: keep the adapters' `stream()` and its tests, and remove the service-level streaming helpers.
- [x] **D10. Branch name.** Decided: keep working on `session_04`. The exercise asks for `pre-session-04`; check at submission whether the `session_04` link is accepted.
- [x] **D11. Detail level.** Decided:
  - The backend always asks the model for the most detailed structured output, whatever the user chose. That response is what is cached.
  - The backend builds the `summary`, `medium` and `detailed` narratives in code from it.
  - Only `narrative` lets the user choose the level. For `phases_table` and `line_items`, the backend applies `detailed` whatever was sent, and returns the applied value.
  - `system.j2` keeps its `detail_level` block, and the endpoint always renders it with `detailed`. The template test stays as the exercise writes it, and the other branches are unused in production.
  - **Deviation from the exercise:** the user's level does not shape the prompt.

| Level | Narrative content |
|---|---|
| `summary` | Total hours, hours per phase, team and duration |
| `medium` | The summary, plus task names and the contingency reason |
| `detailed` | The medium level, plus hours and role per task, and assumptions per phase |

## Mandatory

### Contract and endpoint

- [x] **S4-001-B** Add the `ProjectType`, `DetailLevel` and `OutputFormat` enums, and replace `EstimationRequest.transcription` with `description`, `project_type`, `detail_level` and `output_format`, in `app/schemas/estimation.py` (D4).
- [x] **S4-002-B** Keep the structured output (`EstimationOutputData`, computed totals, `estimation` text, `llm_calls`, `system_prompt_version`). Add `assumptions` to `Phase` (D2), and add `output_format` (D1), the applied `detail_level` (D11) and `source: "llm" | "cache"` to `EstimationResponse`. Rewrite `render_estimation` so `estimation` is a narrative at the applied level (D11).
- [x] **S4-003-B** Change `POST /api/v1/estimate` to take the new request. Render `(system, user)` with the loader, always with `detail_level=detailed` (D11), and send them as separate messages through the existing adapters, keeping the fallback and error mapping.
- [x] **S4-004-B** Remove `POST /api/v1/estimate/chat` and what only it uses: `services/refinement.py`, `services/chat_sessions.py`, `schemas/chat.py`, `schemas/refinement_prompt.py`, `context/refinement/`, `MAX_CLARIFICATION_ROUNDS` and their tests. Check `mock_adapter.py` for refinement-only replies (D9).

### Jinja2 prompts

- [x] **S4-005-B** Add `jinja2` and create `app/prompts/estimation/v1/` with `system.j2`, `user.j2` and `examples.j2`.
  - `system.j2`: role and method from prompt 2.0.0, a block per `detail_level` (D11; none for `output_format`, D1), and `{% include %}` of the examples.
  - `user.j2`: the description inside `<project_description>`, plus the project type.
  - `examples.j2`: two or three examples. 2.0.0 has one, so write one or two more that follow the current output schema.
- [x] **S4-006-B** Add `app/prompts/loader.py` with `render_estimation_prompt(request, version="v1") -> tuple[str, str]`, using `StrictUndefined`, `trim_blocks=True` and `lstrip_blocks=True`. A missing version fails at startup, not on the first request.
- [x] **S4-007-B** Remove the old JSON loader, its schemas and tests (D5). Record `v1` in the prompt log, with the rule that a released version folder is never edited.

### Exact-match cache

New work: the current code has only the provider's prompt cache, which is a different thing.

- [x] **S4-008-B** Add `redisvl`, and settings for the Redis URL and the TTL (`.env.example` too).
- [x] **S4-009-B** Add a cache service. Key: a hash of the canonical JSON of `description`, `project_type`, the prompt version and the response schema hash (D6). Value: the structured LLM response and its model and provider, validated again when read. `estimation`, `output_format` and `detail_level` are built for each request, not read from the stored entry.
- [x] **S4-010-B** Wire it into the endpoint: validate, look up, call the LLM on a miss, store, return. Never cache errors or invalid replies. Store the fallback response when the main LLM call fails and the fallback answers (D8).
- [x] **S4-011-B** Fail open: if Redis is down or an entry is invalid, log a warning and call the LLM.
- [x] **S4-012-B** Log one event per served estimate with `source=llm|cache`, the request ID, prompt version and a short cache key. No description or reply text. A cache hit reports no LLM calls and no cost.

### Frontend

- [ ] **S4-013-F** Add a home page with a "New estimation" button that leads to the form. The button also clears the previous estimate and editor state.
- [ ] **S4-014-F** Replace the chat with the project form: description, project type and detail level inside an `st.form`. Put the output format selector **above** the form, because widgets inside a form don't rerun the app, and show the detail level only for `narrative` (D11). Send those fields to `POST /api/v1/estimate`, with a spinner, and show validation and backend errors.
- [ ] **S4-015-F** Render the response in the existing editable estimate (pricing and Markdown download stay). Show each phase's assumptions (D2). Use the response's `output_format` to choose the view: phases table, line items or narrative, shown above the editor (D1).
- [ ] **S4-016-F** Update the side panel: one estimation step, with source, prompt version, model and provider. A cache hit must appear too: `history_entry` currently drops replies with no `llm_calls`.
- [ ] **S4-017-F** Update `api_client.py` and `metadata.py`, and remove the SSE and chat code and its tests.

### Tests

- [ ] **S4-018-B** `tests/prompts/test_estimation_v1.py`, no network, at least:
  - the description appears inside `<project_description>`;
  - the rendered prompt is the same for every `output_format` (D1);
  - the assumptions instruction is present for `detailed` and absent for `summary`.

  Also test the three narrative levels, and that `detail_level` is forced to `detailed` for the other formats (D11).
- [ ] **S4-019-B** Tests with a fake Redis and a fake LLM: miss then hit (one LLM call), a different keyed field or prompt version misses, a different `output_format` or `detail_level` hits and returns the requested view, errors and invalid replies are not cached, a fallback response is cached (D8), Redis down still answers, and the logs report the source. Update the endpoint, schema and frontend tests for the new contract.

### Infrastructure and docs

- [ ] **S4-020-I** Add a Redis service to `docker-compose.yml` and `docker-compose.real.yml`, with no public port. Use an image with the search module (needed by S4-O1), and decide how to run it without Docker.
- [ ] **S4-021-I** Update the READMEs (how to start and test), the Postman collection and the integration tests.
- [ ] **S4-022-I** `uv run ruff check`, `uv run ruff format --check` and `uv run pytest` pass in `backend/` and `frontend/`, and CI is green.
- [ ] **S4-023-I** Push `session_04` and send the link to Santiago at least two days before the live session (D10).

## Optional

Added to this backlog. The exercise reserves both for the live session, whose solution may differ.

- [ ] **S4-O1-B** Semantic cache with RedisVL `SemanticCache`, checked after an exact-match miss. Filter on project type, prompt version and schema hash, so only the description is matched by meaning. Needs an embedding model and a tuned distance threshold. Add `semantic_cache` as a source.
- [ ] **S4-O2-B** Guardrails. Input: prompt injection (including a description that closes `<project_description>`) and off-topic text. Output: sanity limits beyond the schema, such as hours and duration. Cache only responses that pass.

Bonus items from the exercise:

- [ ] **S4-O3-B** A `v2/` prompt with a deliberate variation, selected with `?prompt_version=v2`. Accept only known versions, since the value picks a folder.
- [ ] **S4-O4-B/F** Optional `reference_projects` in the schema, the form and the template (`{% for %}`). It must also be part of the cache key.
- [ ] **S4-O5-B** Loader logs each render with the prompt version and a content hash.
- [ ] **S4-O6-I** Screenshot or GIF of the new interface.
