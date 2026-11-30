# Estimator frontend

A Streamlit chat for the software estimator, with an editable estimate. It talks to the backend over HTTP and needs no provider API keys. It does need the backend's own key, `BACKEND_API_KEY`.

**Don't expose this app beyond your own machine.** It has no login, and it adds the backend key itself, so anyone who can open it can use the backend (SEC-006).

## What this version does

- Streams the replies of `POST /api/v1/estimate/chat`: clarifying questions, or the refined project context.
- When the project context is ready, shows **Generate estimate**. It sends the context to `POST /api/v1/estimate`.
- Shows the result only as an editable **Proposed Estimation**:
  - **Phases and Tasks:** a heading, name field and table of tasks (task, role, hours) for each phase. Roles come from a fixed list. **Add phase** adds a phase with one empty row, and the trash icon next to a phase heading deletes that phase and its tasks after you confirm. A new phase with no name and no tasks is left out.
  - **Team:** one line for each role assigned to a task, with its hours, hourly rate in USD, number of people, and full-time or part-time. People and time start as the model proposed them. A role you add starts as one full-time person with no rate. A role's settings return if you use it again. People and time don't change the price.
  - **Contingency:** the buffer as a percentage of the task hours, with the model's reason.
  - **Other Costs:** an empty table for costs such as licences or infrastructure. Enter each cost's total for the project.
  - **Time:** the suggested minimum and maximum weeks, the task and total hours, and the fewest weeks the busiest role needs: its hours plus contingency, divided by its people times 40 hours a week full-time or 20 part-time. It ignores task dependencies, meetings and holidays. If your maximum is lower, the app warns you and changes nothing.
  - **Price:** labor (hours × rate), contingency (that percentage of labor), other costs and total. While a role has no rate, labor, contingency and total show as incomplete. A missing rate is never counted as 0.

  You set every price. The model suggests none, and your rates and costs are never sent to the backend.

  There is no project summary, because the estimate doesn't include one.
- **Show metadata** appears after the first reply and opens a sidebar with the LLM calls, grouped into **Refinement step** and **Estimation step**. Each step has its totals and one **Call N** section per reply, with latency, retries, tokens, cache, cost and the request ID. When the fallback answered, the section shows both attempts.
  - `—` means unknown, not zero. A total that leaves out unknown values says how many, such as `(+ 1 unknown)`. The mock has no prices, so a dry run shows no cost.
  - Replies that fail completely are not listed, so the totals can be lower than what you are billed. The backend logs and traces have every call.
  - The button is disabled while a call runs, because clicking it would interrupt the call. On desktop it is the only way to show or hide the sidebar.
- **Download .md** saves the edited estimate. It is disabled while a field is invalid, and the problems are listed. A missing rate doesn't disable it: the file says the price is incomplete. The file shows your hourly rates, so check it before sharing it.
- Keeps everything on screen for the browser session. Reloading the page clears it, including your edits, rates and costs, so download the file first.

The downloaded file holds your edited version, in the same sections. The backend's `estimation` text is not shown. Nothing is saved on the backend. The context is sent in the `transcription` field until the backend renames it (S3-027-B), so the transcription length limits apply to it too.

The backend keeps the conversation and sends all of it to the model. The app sends only the new message: the transcript first, then each answer with the `session_id` from the previous reply. The transcript and your answers together must fit the backend's transcription length limits. When the project context is ready, the input is disabled.

The backend keeps conversations in memory for up to an hour after the last reply. If it restarts or the conversation expires, the app asks you to paste the transcript again.

## Run

To run both services with Docker Compose (dry run only), see [the project README](../README.md#run-with-docker-compose-dry-run).

To run the frontend alone, start the backend first (see `../backend/README.md`). Then, from this folder:

```bash
uv sync
uv run streamlit run streamlit_app.py --server.address=127.0.0.1
```

The app opens at http://localhost:8501.

### Settings

Copy `.env.example` to `.env` and fill it in. A variable set in the shell takes priority over `.env`.

| Variable | Required | Description |
|----------|----------|-------------|
| `BACKEND_API_KEY` | Yes | The same value as the backend's `BACKEND_API_KEY`. The app sends it in the `X-API-Key` header, and stops with an error if it is missing or invalid. |
| `API_BASE_URL` | No | Backend URL. Defaults to `http://localhost:8001`. |

The backend's `make dry-run` uses port 8002:

```bash
API_BASE_URL=http://localhost:8002 uv run streamlit run streamlit_app.py --server.address=127.0.0.1
```

### Container

The `Dockerfile` copies only `streamlit_app.py`, `api_client.py`, `estimate.py`, `pricing.py` and `metadata.py`. Add any new module or folder to its `COPY` line, or the app will fail when it imports it. Compose sets `API_BASE_URL=http://backend:8002` and passes `BACKEND_API_KEY` to both services.

## Test

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
```
