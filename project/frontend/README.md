# Estimator frontend

A Streamlit app for the software estimator: describe a project, get an estimate you can edit, price in US dollars and download as Markdown. It talks to the backend over HTTP and needs no provider API keys. It does need the backend's own key, `BACKEND_API_KEY`.

**Don't expose this app beyond your own machine.** It has no login, and it adds the backend key itself, so anyone who can open it can use the backend (SEC-006).

## What this version does

- **Home:** a **New estimation** button opens the form.
- **Form:** the output format is chosen above the form: phases table, line items or narrative. Inside the form are the project description (20 to 2000 characters), the project type, and, for the narrative only, the detail level. **Generate estimate** sends them to `POST /api/v1/estimate`. A description that is too short is not sent. Errors from the backend, such as a validation error or a rejected key, are shown on the form, which stays open so you can correct it. **Back** returns to the home page.
- **Estimate:** the page starts with the answers you sent: a tag each for the project type and the output format, the detail level too for the narrative, and the description as a quote. Then the view for the chosen format:
  - **Phases table:** one row per phase, with its number of tasks and its hours.
  - **Line items:** one row per task, with its phase, role and hours.
  - **Narrative:** the backend's text, at the detail level you chose.

  This view comes from the backend's reply and does not change. **Edit full estimation** opens the editable estimate on a page of its own.
- **Editable estimate:** the same structure as before, with the model's assumptions for each phase listed under it. The assumptions are read-only. **Back to estimate** returns to the view. Your edits are kept when you go back and forth, until you start a new estimation.
  - **Phases and Tasks:** a heading, name field and table of tasks (task, role, hours) for each phase. Roles come from a fixed list. **Add phase** adds a phase with one empty row, and the trash icon next to a phase heading deletes that phase and its tasks after you confirm. A new phase with no name and no tasks is left out.
  - **Team:** one line for each role assigned to a task, with its hours, hourly rate in USD, number of people, and full-time or part-time. People and time start as the model proposed them. A role you add starts as one full-time person with no rate. A role's settings return if you use it again. People and time don't change the price.
  - **Contingency:** the buffer as a percentage of the task hours, with the model's reason.
  - **Other Costs:** an empty table for costs such as licences or infrastructure. Enter each cost's total for the project.
  - **Time:** the suggested minimum and maximum weeks, the task and total hours, and the fewest weeks the busiest role needs: its hours plus contingency, divided by its people times 40 hours a week full-time or 20 part-time. It ignores task dependencies, meetings and holidays. If your maximum is lower, the app warns you and changes nothing.
  - **Price:** labor (hours × rate), contingency (that percentage of labor), other costs and total. While a role has no rate, labor, contingency and total show as incomplete. A missing rate is never counted as 0.

  You set every price. The model suggests none, and your rates and costs are never sent to the backend.
- **New estimation**, on either page, discards the estimate and every edit, without asking first. The output format you chose stays selected.
- **Show metadata**, on either page, opens a sidebar with the **Estimation step**: its totals, then one section per estimate with its source (`LLM`, or `Cache` when the backend served it from its cache), prompt version, model, provider and LLM calls.
  - A cache hit makes no LLM call, so its section says so and its totals are zero.
  - `—` means unknown, not zero. A total that leaves out unknown values says how many, such as `(+ 1 unknown)`. The mock has no prices, so a dry run shows no cost.
  - Estimates that fail completely are not listed, so the totals can be lower than what you are billed. The backend logs and traces have every call.
  - The button is disabled while a call runs, because clicking it would interrupt the call. On desktop it is the only way to show or hide the sidebar.
- **Download .md**, on the editable estimate, saves the edited estimate, in the same sections as the editor. It does not include the narrative or the assumptions. It is disabled while a field is invalid, and the problems are listed. A missing rate doesn't disable it: the file says the price is incomplete. The file shows your hourly rates, so check it before sharing it.
- Keeps everything on screen for the browser session. Reloading the page clears it, including your edits, rates and costs, so download the file first. Nothing is saved on the backend.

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

The tests cover the API client, the metadata, the estimate rules and the app's screens. The app tests run the script with Streamlit's `AppTest` and a fake backend, so they need no running backend.
