# Testing rules

Rules for writing and maintaining tests in `backend/` and `frontend/`. Follow them when you add, change or review a test.

## 1. What a test is for

- A test protects a **behavior someone could break by mistake**. If it cannot fail for a real reason, don't write it.
- Do not test the framework or a library (Pydantic `frozen`, `lru_cache`, Streamlit widgets). Test what *our* code decides.
- Do not restate configuration or constants (enum lists, default values already covered elsewhere). A test that fails on every legitimate change is noise.
- Before adding a test, search for one that already covers the behavior. Extend or parametrize it instead of adding a near-copy.

## 2. One behavior, one layer

Test each behavior at the **lowest layer that can prove it**, and once.

| Layer | Where | Use it for |
|---|---|---|
| Unit | `backend/tests/unit/<package>/`, `frontend/tests/` | Logic of one module, with fakes for its neighbours |
| Router (HTTP) | `backend/tests/unit/routers/` | Status codes, auth, request IDs, wiring. Not business logic |
| Prompt | `backend/tests/prompts/` | What a rendered prompt contains |
| Integration | `backend/tests/integration/` | Real provider, full path. Costs money |

- If the service test proves a cache hit, the router needs **one** test that the wiring works, not a second copy of every case.
- Do not assert the same rendering or rule in both `frontend/tests/test_estimate.py` and `test_app.py`.

## 3. Structure and naming

- The test file mirrors the source: `app/services/x.py` → `tests/unit/services/test_x.py`.
- Name tests as the behavior, in plain words: `test_failed_call_is_not_cached`, not `test_cache_2`.
- One behavior per test. Several assertions are fine if they describe the same behavior.
- Arrange / act / assert, with no logic (loops, `if`) in the test body. Use `pytest.mark.parametrize` for tables of cases.
- If three or more tests differ only by an input or a status code, make them one parametrized test.
- Shared builders go in `backend/tests/helpers/`. Fixtures used by one file stay in that file.

## 4. Isolation

- Unit tests never touch the network, a real Redis, a real LLM or the real clock. Use the fakes in `tests/helpers/` (`fake_provider`, `cache`, `llm`, `logs`).
- Tests must not depend on order or on another test's state. Clear caches (`lru_cache`, settings) and restore env vars with `monkeypatch`.
- Never read the real `.env`. Set env vars explicitly in the test.
- A test that sleeps for real time is a bug. Inject the delay or fake the clock.

## 5. Integration tests

- Live in `backend/tests/integration/`, are marked automatically and are skipped unless `--run-integration` is passed.
- Keep them **few**: one happy path per provider, parametrized on the provider, not one file per provider.
- Never add an integration test for something a unit test with the fake provider can prove.
- Keys come from `tests/integration/.env.integration`, never from the code.

## 6. Security and privacy

Keep and extend these checks when you touch the related code:

- API keys, Redis URLs and passwords never appear in logs, errors or reprs.
- Project descriptions and model replies never appear in logs outside the allowed debug case.
- Invalid input is rejected **without echoing** the value.

When a change adds a new log, error or setting, add the matching leak assertion to the existing test, not a new file.

## 7. Maintaining tests

- **Change the behavior → change the test in the same commit.** Never delete or weaken an assertion just to make a failure go away. Understand why it failed first.
- **Fix a bug → add the test that would have caught it**, and see it fail before the fix.
- **Remove a feature → remove its tests.** Dead tests hide real gaps.
- Do not leave `skip`, `xfail` or commented-out tests without a reason and a backlog item.
- A flaky test is fixed or removed within the week. Do not retry it until it passes.
- Review the suite when a session ends: look for overlap between layers, tests that only mirror constants, and cases that should be parametrized.

## 8. Before you commit

Run both suites and the linter. All must pass.

```bash
cd backend  && uv run pytest && uv run ruff check .
cd frontend && uv run pytest && uv run ruff check .
```

Integration tests are run by hand, only when provider code changed:

```bash
cd backend && uv run --env-file tests/integration/.env.integration pytest tests/integration --run-integration
```

## 9. Checklist for a new test

- [ ] It fails if the behavior breaks (I checked).
- [ ] No existing test already covers it.
- [ ] It sits in the lowest layer that can prove it.
- [ ] No network, real clock or shared state.
- [ ] Its name says the behavior.
- [ ] If it handles secrets or content, it checks nothing leaks.
