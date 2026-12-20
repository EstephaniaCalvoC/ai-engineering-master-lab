# Estimator frontend

A Streamlit app for the software estimator: describe a project, get an estimate you can edit, price in US dollars and download as Markdown. It talks to the backend over HTTP and needs no provider API keys. It does need the backend's own key, `BACKEND_API_KEY`.

**Don't expose this app beyond your own machine.** It has no login, and it adds the backend key itself, so anyone who can open it can use the backend (SEC-006).

## What this version does

- **Home:** the list of **Active sessions** (the ones that have an estimate, the latest worked on first, each with its project name or first message) and a **New estimation** button. **Open** shows a session again where you left it, with its estimate, conversation, project tags, metadata sidebar and the edits you made in the editor. The list comes from `GET /api/v1/sessions`. The backend has no users, so it lists every session it holds, not only yours.
- **Conversation:** **New estimation** opens a new conversation with the backend (`POST /api/v1/sessions`) and keeps its `session_id`. Each estimate you ask for from that session's page is the next turn of the conversation, so the backend remembers the project, and "now add payments" changes the same project. If the backend cannot be reached, a warning is shown and sending is blocked until the next run succeeds. If the backend forgot the conversation (for example after a restart), the app says so: on the form it opens a new one and you send your message again, and on an estimate page it goes back to the list.
- **Form:** the output format is chosen above the form: phases table, line items or narrative. Inside the form are the transcript (20 to 2000 characters), optional attachments, the project type, and, for the narrative only, the detail level. **Attachments** accepts PDF and Word (`.docx`) files, several at a time. Their text is added to the transcript by the backend. **Generate estimate** sends them to `POST /api/v1/sessions/{session_id}/estimate`. A transcript that is too short is not sent. Errors from the backend, such as a validation error, a rejected key or a bad file (the message names it), are shown on the form, which stays open so you can correct it. **Back** returns to the list of sessions.
- **Estimate:** the page starts with **What we know about the project**: blue tags for the project name, the team size and each technology, and the agreed scope as a line. The backend infers them from what you wrote across the conversation, and they update each turn. They are not shown until something is known. These are different from the metadata of the sidebar, which is about the LLM calls. Then come the answers you sent: a tag each for the project type and the output format, the detail level too for the narrative, the transcript as a quote and the names of the attached files. Then the view for the chosen format:
  - **Phases table:** one row per phase, with its number of tasks and its hours.
  - **Line items:** one row per task, with its phase, role and hours.
  - **Narrative:** the backend's text, at the detail level you chose.

  This view comes from the backend's reply and does not change. **Edit full estimation** opens the editable estimate on a page of its own.
- **Editable estimate:** the same structure as before, with the model's assumptions for each phase listed under it. The assumptions are read-only. **Back to estimate** returns to the view. Your edits are kept when you go back and forth, until you start a new estimation. Your edits survive **Back to sessions** too, for as long as this browser tab is open.
  - **Phases and Tasks:** a heading, name field and table of tasks (task, role, hours) for each phase. Roles come from a fixed list. **Add phase** adds a phase with one empty row, and the trash icon next to a phase heading deletes that phase and its tasks after you confirm. A new phase with no name and no tasks is left out.
  - **Team:** one line for each role assigned to a task, with its hours, hourly rate in USD, number of people, and full-time or part-time. People and time start as the model proposed them. A role you add starts as one full-time person with no rate. A role's settings return if you use it again. People and time don't change the price.
  - **Contingency:** the buffer as a percentage of the task hours, with the model's reason.
  - **Other Costs:** an empty table for costs such as licences or infrastructure. Enter each cost's total for the project.
  - **Time:** the suggested minimum and maximum weeks, the task and total hours, and the fewest weeks the busiest role needs: its hours plus contingency, divided by its people times 40 hours a week full-time or 20 part-time. It ignores task dependencies, meetings and holidays. If your maximum is lower, the app warns you and changes nothing.
  - **Price:** labor (hours × rate), contingency (that percentage of labor), other costs and total. While a role has no rate, labor, contingency and total show as incomplete. A missing rate is never counted as 0.

  You set every price. The model suggests none, and your rates and costs are never sent to the backend.
- **Layout:** the estimate and the editable estimate share one page layout: the conversation (actions, project tags, every message) on the left, and the estimate or the editor on the right.
- **Add more information**, below the estimate: a message and optional PDF or Word files, sent with **Update estimate** as the next turn of the same conversation. It keeps the project type, detail level and output format of the estimate, and replaces the estimate, so your edits to it are discarded. A message that is too vague keeps the estimate and the text, and shows what is missing. With the mock backend, add `[[mock:vague]]` to try that.
- **Back to sessions**, on either page, returns to the list. Nothing is discarded: the backend keeps the conversation and this tab keeps your editor edits. **New estimation** (on the list) starts another conversation from an empty form, and the one you left stays in the list. There is no button to restart a conversation: start a new estimation instead.
- **Show metadata**, on either page, opens a sidebar with the **Estimation step**: its totals, then one section per estimate with its source (`LLM`, or `Cache` when the backend served it from its cache), prompt version, model, provider and LLM calls.
  - A cache hit makes no LLM call, so its section says so and its totals are zero.
  - `—` means unknown, not zero. A total that leaves out unknown values says how many, such as `(+ 1 unknown)`. The mock has no prices, so a dry run shows no cost.
  - Estimates that fail completely are not listed, so the totals can be lower than what you are billed. The backend logs and traces have every call.
  - The button is disabled while a call runs, because clicking it would interrupt the call. On desktop it is the only way to show or hide the sidebar.
- **Download .md**, on the editable estimate, saves the edited estimate, in the same sections as the editor. It does not include the narrative or the assumptions. It is disabled while a field is invalid, and the problems are listed. A missing rate doesn't disable it: the file says the price is incomplete. The file shows your hourly rates, so check it before sharing it.
- Keeps everything on screen for the browser session. Reloading the page clears it, including your edits, rates and costs, so download the file first. Your rates and costs are never saved on the backend. The conversation itself is kept in the backend's memory only, so a reload or a backend restart loses it.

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

The tests cover the API client (including the session calls and multipart uploads), the metadata, the estimate rules and the app's screens (the conversation, the uploader, the project tags and the list of sessions). The app tests run the script with Streamlit's `AppTest` and a fake backend, so they need no running backend.
