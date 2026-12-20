# Session 05 backlog: conversational memory and attachments

Source: [s5_exercise.txt](../s5_exercise.txt), adapted to the code from session 04. Deadline: Sunday, December 20.

IDs ending in `-B` are backend, `-F` frontend, `-I` infrastructure and docs.

## Target flow

1. The page loads and the frontend calls `POST /api/v1/sessions`, then keeps `session_id` in `st.session_state`.
2. The user writes a transcript and optionally attaches PDF or Word files.
3. The frontend sends `multipart/form-data` to `POST /api/v1/sessions/{session_id}/estimate`.
4. The backend extracts the attachment text (Path B), appends it to the transcript, and renders the prompt with the history and the `<project_metadata>` block.
5. The LLM returns the estimate, validated by the existing schema and guardrails.
6. The backend saves the turn in the history (sliding window) and updates `project_metadata`.
7. The frontend renders the estimate and shows `project_metadata` in the side panel.
8. "New estimation" calls `POST /api/v1/sessions` again and starts from an empty form; the earlier sessions stay in a list on the home page, and "Back to sessions" returns to it.

## Open decisions (settle before coding)

Each has a proposal. Tick it once decided, and write the choice if it differs.

- [x] **D1. Attachment path.** Decided: **Path B**, local extraction with `pypdf` and `python-docx`. Provider-independent (we use LiteLLM with fallback), no Files API coupling, and it prepares for RAG chunking. Limits: scanned PDFs and diagrams give no text.
- [x] **D2. How to extract `project_metadata`.** Decided: **LLM extractor**, a second call with a prompt that returns the `ProjectMetadata` JSON, validated by Pydantic. More robust than regexes over a structured estimate; costs one extra call per turn. Fails open: if it fails, keep the old metadata and log a warning.
- [x] **D3. Caches and sessions.** Decided: session requests **skip both caches**, because the answer depends on history and metadata, which are not in the key. The existing `POST /api/v1/estimate` keeps its caches unchanged.
- [x] **D4. Existing `POST /api/v1/estimate`.** Decided: keep it (stateless use case, existing tests). The session endpoint reuses the same pipeline pieces (adapters, fallback, guardrails, narrative).
- [x] **D5. Session request fields.** Decided: the session endpoint takes `transcript` and `attachments` as the exercise says, plus the existing `project_type`, `detail_level` and `output_format` as optional form fields with the same defaults, so the response and the frontend views stay the same.
- [x] **D6. Prompt version.** Decided:
  - The estimation prompt gets a new `prompts/estimation/v2/` with `system.j2` (adds `<project_metadata>`), `user.j2` and `examples.j2` copied from v1. `v1` is not edited (the S04 rule). The session endpoint uses `v2`, the old endpoint stays on `v1`.
  - The metadata extractor (D2) has **its own prompt and version**, in a separate folder `prompts/metadata_extraction/v1/` (`system.j2`, `user.j2`), with its own active version and loader function. It evolves independently of the estimation prompt, and the prompt log records both.
- [x] **D7. History shape and `MAX_TURNS`.** Decided: `MAX_TURNS=6` as a setting; one turn is a user+assistant pair; the assistant message stored is the narrative of the estimate, not the full JSON, to keep tokens low. The system prompt is rebuilt each call, never stored in the window.
- [x] **D8. Limits and errors.** Decided: unknown `session_id` returns 404; allowed types `application/pdf` and the `.docx` MIME.
  - Limits, all settings: at most 5 files, 5 MB each, 10 MB in total, and a cap on the characters of extracted text.
  - Errors: 404 unknown session, 415 wrong type, 413 too large or too many files, 422 corrupt, encrypted or empty (no text) file. Each message names the file.
  - The extracted text goes through the existing input guardrail.
- [x] **D9. Concurrency.** Decided: one `asyncio.Lock` per session, so two simultaneous turns do not interleave history writes.
- [x] **D10. Branch name.** Decided: keep working on `session_05`. The exercise asks for `pre-session-05`; check at submission whether the `session_05` link is accepted.

## Mandatory

### Session state

- [x] **S5-001-B** Create `app/services/sessions.py` with `ProjectMetadata` (Pydantic: `project_name`, `assumed_team_size`, `mentioned_technologies`, `agreed_scope`), `ConversationHistory` (bounded, sliding window, discards the oldest pairs, `MAX_TURNS` setting, default 6; D7) and `Session`. A `SessionStore` holds them in an in-process dict by `session_id`. Docstrings explain why the volatility is accepted (no database, lost on restart).
- [x] **S5-002-B** `ConversationHistory.to_messages_list(system_prompt)` returns the array for the LLM, with the system prompt first and always present. The system prompt is regenerated each call from the current `project_metadata` (S5-008-B).

### Endpoints

- [x] **S5-003-B** `POST /api/v1/sessions` returns `{"session_id": "<uuid4>"}`. Same API-key protection as the other routes.
- [x] **S5-004-B** `POST /api/v1/sessions/{session_id}/estimate`, `multipart/form-data`: `transcript` (string, same length limits as `description`), `attachments` (optional `list[UploadFile]`) and the optional fields of D5. Returns the existing `EstimationResponse`. Unknown session: 404 (D8). Keep the error mapping of the current router (400 guardrail, 429, 503, 502).
- [x] **S5-005-B** Service function for the session turn: read session, render prompt (D6), call the LLM with history + new user message through the existing adapters, fallback and output guardrails (D3: no cache), then append the turn to the history and update metadata. Do not save the turn if the call fails or the reply is invalid.
- [x] **S5-006-B** Log one event per session turn: request ID, a short session id, turn count, history length after trimming, attachment count and metadata updated yes/no. No transcript, attachment text or reply text.

### Attachments

- [x] **S5-007-B** (Path B, D1) Add `python-multipart` (if missing), `pypdf` and `python-docx`. New `app/services/attachments.py`: extract text from PDF and DOCX, reject other types, enforce the limits (D8), and return text blocks. The text is appended to the transcript with `--- attachment: filename.pdf ---` separators. Extraction runs in a thread (`asyncio.to_thread`) so it does not block the event loop.

### Prompts and metadata

- [x] **S5-008-B** Create `prompts/estimation/v2/` (D6). `system.j2` gets a `<project_metadata>` block from the current metadata; with empty metadata the block is also empty. `loader.py` accepts the metadata and renders v2. Update the prompt log.
- [x] **S5-009-B** Metadata extractor (D2): its own prompt in `prompts/metadata_extraction/v1/` (D6) with its own loader function and active version, a call through the adapters with a structured output of `ProjectMetadata`, and a merge rule (new non-empty values overwrite, technologies are united without duplicates). Fails open. Its LLM call is logged and costed like the others.

### Frontend

- [x] **S5-010-F** Create the session on page load and save `session_id` in `st.session_state`. Add `create_session()` and the session estimate call (multipart) to `api_client.py`.
- [x] **S5-011-F** Replace the single description with a transcript field plus `st.file_uploader(accept_multiple_files=True, type=["pdf", "docx"])`. Keep project type, detail level and output format. Show validation and backend errors.
- [x] **S5-012-F** Show the current `project_metadata` as tags above the estimate, apart from the call metadata of the sidebar (decided with the tutor: they are different things). Needs it in the response: S5-013-B.
- [x] **S5-013-B** Return `project_metadata` and the turn number in the session response (an extra field on a session-specific response model, not on `EstimationResponse` used by the old endpoint, to keep that contract).
- [x] **S5-014-F** (superseded by S5-028) "New conversation" button: calls `POST /sessions` again and clears the estimate, editor and metadata state.

### Tests

- [x] **S5-015-B** Unit tests, no network: `ConversationHistory` window (keeps the system prompt, drops oldest pairs, exactly `MAX_TURNS`), `ProjectMetadata` merge, attachment extraction (small PDF and DOCX fixtures built in the test, unsupported type, size limit), v2 prompt (block present with metadata, empty without), session store (unknown id, UUID format).
- [x] **S5-016-B** Integration test with `httpx.AsyncClient` and a fake LLM: two chained requests, and `project_metadata` is updated after each.
- [x] **S5-017-B** Integration test with an attached PDF: a field of the output changes when the attachment is added (the fake LLM reacts to the attachment marker in the prompt, and the test also asserts the separator reached the prompt).
- [x] **S5-018-B** Integration test: 8 turns in the same session, and the messages sent to the LLM never contain more than `MAX_TURNS` pairs.
- [x] **S5-019-F** Frontend tests for the new `api_client` calls and the metadata panel helper.

### Infrastructure and docs

- [x] **S5-020-I** Update the backend and frontend READMEs: how to run, how to test, **which attachment path was chosen and why** (D1), **how `project_metadata` is extracted and why** (D2), the new endpoints, and the new settings in `.env.example`.
- [x] **S5-021-I** Update the Postman collection with the two endpoints (a multipart request).
- [x] **S5-024-F** Follow-up form on the estimate page ("Add more information": text, optional PDF/Word files, "Update estimate"). It sends the next turn of the same conversation with the choices of the current estimate, and replaces the estimate (and discards editor edits, said under the form). Before, the only way to add information was "New estimation", which cleared the form and read as a restart. Errors and the out-of-scope notice stay on the estimate page with the text kept.
- [x] **S5-025-B** Dry run covers the session flow: `[[mock:vague]]` returns low confidence (out_of_scope path), and the mock estimate grows with each earlier turn and names the attached files. Documented in the backend README.
- [x] **S5-026-B/F** A turn needs a message, an attachment or both: no minimum length (the 2000 maximum stays). The backend returns 422 `Send a message, an attachment or both.` when both are empty; `transcript` is optional in the form. The frontend applies the same rule before sending, in the form and in the follow-up form. Supersedes the "same length limits as `description`" of S5-004-B and the minimum in D5.
- [x] **S5-027-F** The estimate page shows the whole conversation: every message the backend saved, oldest first as quotes with their attachment names, kept across "New estimation" and cleared by starting a new estimation (or a lost session). An out-of-scope turn is not saved by the backend, so it is not listed.
- [x] **S5-028-B/F** Sessions list instead of the two buttons. The home page lists the active sessions (`GET /api/v1/sessions`: only those with a saved turn, latest first) and **Open** shows one again (`GET /api/v1/sessions/{id}`: metadata, the user's messages, the choices of the last turn and the reply of each saved turn, from the new `Session.turns`). "New estimation" opens a new session (`POST /sessions`, no longer at page load, so empty sessions are not created by just visiting); "Back to sessions" replaces "New conversation" and the old "New estimation" on the estimate pages. The editor draft of each session is kept in the tab (`workspaces`), because the backend does not know the edits. Limits: no users, so every holder of the API key sees every session; `Session.turns` is not trimmed by the window and nothing evicts old sessions; out-of-scope replies are not saved, so they are missing from the reopened metadata panel.
- [ ] **S5-022-I** `uv run ruff check`, `uv run ruff format --check` and `uv run pytest` pass in `backend/` and `frontend/`, and CI is green. (Local checks pass in both projects as of 2026-12-19. Still to confirm: CI green after the push.)
- [ ] **S5-023-I** Push `session_05` and send the link to Lia (lia@lidr.co or WhatsApp) before the deadline (D10). Optional screenshot or GIF of three turns with the metadata panel visible.

## Done criteria (from the exercise, mapped)

| Criterion | Items |
|---|---|
| `POST /sessions` returns a `session_id` | S5-003-B |
| Session estimate accepts multipart and returns the existing schema | S5-004-B, S5-007-B |
| The LLM keeps the project across turns | S5-002-B, S5-005-B, S5-008-B |
| `project_metadata` updates visibly | S5-009-B, S5-012-F |
| History respects the window | S5-001-B, S5-018-B |
| README with the path and the extraction method | S5-020-I |
| Step 7 tests pass | S5-016-B, S5-017-B, S5-018-B |

## Out of scope (reserved for the live session)

Cumulative summary and anchors, dynamic tiering, memory persistence, web search and function calling, Actor-Critic-Boss.
