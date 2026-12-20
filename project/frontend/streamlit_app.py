"""Home page, a form for the project, the estimate, and its editable version on a page of
its own."""

import os
from pathlib import Path
from uuid import uuid4

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from api_client import (
    SESSION_NOT_FOUND,
    ApiClientError,
    create_session,
    create_session_estimate,
    get_session,
    list_sessions,
)
from estimate import (
    DETAIL_LEVELS,
    OUTPUT_FORMATS,
    PROJECT_TYPES,
    ROLES,
    agreed_scope,
    assigned_roles,
    build_estimate,
    default_member,
    empty_phase,
    escape_markdown,
    format_hours,
    format_weeks,
    line_item_rows,
    phase_sections,
    phases_table_rows,
    project_metadata_tags,
    quote_markdown,
    request_tags,
    team_settings,
    to_markdown,
)
from metadata import (
    ESTIMATION,
    attempt_title,
    call_sections,
    format_source,
    format_text,
    history_entry,
    markdown_table,
    step_entries,
    totals,
)
from pricing import FULL_TIME_WEEKLY_HOURS, PART_TIME_WEEKLY_HOURS, format_usd
from sessions import history_from_detail, session_caption, session_title

load_dotenv(Path(__file__).with_name(".env"))
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8001")
# Secret: never show it, log it or put it in st.session_state
BACKEND_API_KEY = os.getenv("BACKEND_API_KEY", "").strip()

# The backend's limit on the text of a message. There is no minimum: a turn needs a
# message, an attachment or both.
DESCRIPTION_MAX = 2000
DEFAULT_PROJECT_TYPE = "web_saas"
DEFAULT_OUTPUT_FORMAT = "narrative"
DEFAULT_DETAIL_LEVEL = "detailed"

HOME = "home"
FORM = "form"
ESTIMATE = "estimate"
EDIT = "edit"

# Everything that belongs to one estimate. "New estimation" removes all of it, so the next
# estimate starts clean. The widget keys are removed by prefix, because the editor's keys
# include the id of each phase.
ESTIMATE_STATE_KEYS = (
    "result",
    "submitted_request",
    "draft",
    "phases",
    "costs",
    "team_settings",
    "llm_history",
    "show_metadata",
    "contingency_percent",
    "cost_editor",
    "min_weeks",
    "max_weeks",
    "description",
    "attachments",
    "followup_round",
    "project_type",
    "detail_level",
)
ESTIMATE_STATE_PREFIXES = (
    "phase_name_",
    "phase_tasks_",
    "delete_phase_",
    "team_",
    "metadata_",
    "followup_",
)

# The backend's key check and the app's screens need the same session state, so these
# defaults are set on every run. A widget key that Streamlit has dropped gets its default
# back here.
st.session_state.setdefault("screen", HOME)
st.session_state.setdefault("description", "")
st.session_state.setdefault("project_type", DEFAULT_PROJECT_TYPE)
st.session_state.setdefault("output_format", DEFAULT_OUTPUT_FORMAT)
st.session_state.setdefault("detail_level", DEFAULT_DETAIL_LEVEL)
# The backend's reply to the last estimate: the structured estimate and its metadata
st.session_state.setdefault("result", None)
# The form's answers as they were sent with that estimate. The form is not shown on the
# estimate page, so Streamlit forgets its widgets.
st.session_state.setdefault("submitted_request", None)
# The editor's values as they were after its last run. Streamlit forgets the editor's
# widgets while the estimate page is shown, so the next visit starts from these.
st.session_state.setdefault("draft", None)
# The phases the editor is showing. They stay the same during one visit to the editor,
# because a table resets when its data changes.
st.session_state.setdefault("phases", [])
# The rate, people and part-time of each role. Kept apart from the widgets, because
# Streamlit forgets a widget's value when it is not drawn, as when a role has no tasks.
st.session_state.setdefault("team_settings", {})
# The follow-up form of the estimate page is keyed by this number. Raising it gives the
# form new, empty widgets, because a widget's value cannot be reset once it is drawn.
st.session_state.setdefault("followup_round", 0)
st.session_state.setdefault("estimate_requested", False)
st.session_state.setdefault("estimate_error", None)
# Message for a description the backend found too vague to estimate
st.session_state.setdefault("estimate_notice", None)
# One entry for each estimate the backend served, for the metadata panel
st.session_state.setdefault("llm_history", [])
st.session_state.setdefault("show_metadata", False)
# The backend conversation being worked on (S5-010-F). None on the home page, until the
# user starts a new estimation or opens a session from the list.
st.session_state.setdefault("session_id", None)
st.session_state.setdefault("session_error", None)
# A message for the home page, such as why a session is gone
st.session_state.setdefault("home_notice", None)
# The editor's draft of each session this tab left, by session id: the backend does not
# know the edits, so they are kept here to reopen the session where it was.
st.session_state.setdefault("workspaces", {})
# What the backend inferred about the project in this conversation (`project_metadata`).
# It belongs to the conversation, not to one estimate.
st.session_state.setdefault("project_metadata", {})
# Turns the backend saved in this conversation. 0 means the conversation is empty.
st.session_state.setdefault("turn_number", 0)
# What the user sent in this conversation, one entry for each turn the backend saved:
# {"text": ..., "attachments": [names]}. Like the metadata, it belongs to the
# conversation.
st.session_state.setdefault("conversation", [])

# "locked" removes Streamlit's own collapse control on desktop, so only our button shows
# and hides the sidebar. With both, a collapsed sidebar stayed collapsed after our button
# showed it again.
# "wide" gives the estimate page and the editor the full width. The home page and the form
# are drawn in a narrower column (see the end of this file), because a form that wide is
# hard to read.
st.set_page_config(
    page_title="Software Estimator", layout="wide", initial_sidebar_state="locked"
)

# The backend only accepts printable ASCII keys, and other text cannot go in a header
if not (
    BACKEND_API_KEY and BACKEND_API_KEY.isascii() and BACKEND_API_KEY.isprintable()
):
    st.title("Software Estimator")
    st.error(
        "BACKEND_API_KEY is missing or invalid. Set it to the backend's key and "
        "restart the app."
    )
    st.stop()


def ensure_session() -> None:
    """Open the backend session once per browser tab, when the page loads.

    A failure is kept in `session_error` and the page still works, so the user sees why
    there is no conversation. The next run tries again.
    """
    if st.session_state.session_id is not None:
        return
    try:
        st.session_state.session_id = create_session(
            API_BASE_URL, api_key=BACKEND_API_KEY
        )
        st.session_state.session_error = None
    except ApiClientError as exc:
        st.session_state.session_error = str(exc)


def go_home() -> None:
    """Back to the list of sessions. An estimate on screen is put away first: its editor
    draft is kept for when the session is opened again, and the page state is cleared."""
    if st.session_state.result is not None:
        leave_session()
    st.session_state.screen = HOME
    st.session_state.estimate_error = None
    st.session_state.estimate_notice = None


def clear_estimate_state() -> None:
    for key in list(st.session_state):
        if key in ESTIMATE_STATE_KEYS or key.startswith(ESTIMATE_STATE_PREFIXES):
            del st.session_state[key]
    st.session_state.estimate_requested = False
    st.session_state.estimate_error = None
    st.session_state.estimate_notice = None


def reset_session_state() -> None:
    """Forget the session on screen. The backend keeps it: it can be opened again."""
    st.session_state.project_metadata = {}
    st.session_state.turn_number = 0
    st.session_state.conversation = []
    st.session_state.session_id = None
    st.session_state.session_error = None


def leave_session() -> None:
    session_id = st.session_state.session_id
    if session_id is not None and st.session_state.draft is not None:
        st.session_state.workspaces[session_id] = {
            "draft": st.session_state.draft,
            "team_settings": st.session_state.team_settings,
        }
    clear_estimate_state()
    reset_session_state()


def start_new_estimation() -> None:
    # Runs before the rerun, so the screen and the cleared widgets change together.
    # Dropping the id makes the form open a new backend session (ensure_session): its
    # history and metadata start empty. The sessions already worked on stay in the list.
    clear_estimate_state()
    reset_session_state()
    st.session_state.home_notice = None
    st.session_state.screen = FORM


def open_session(session_id: str) -> None:
    """Show a session of the list again, where the user left it."""
    st.session_state.home_notice = None
    try:
        detail = get_session(
            API_BASE_URL, session_id=session_id, api_key=BACKEND_API_KEY
        )
    except ApiClientError as exc:
        st.session_state.home_notice = (
            "That session is gone, for example after a backend restart."
            if exc.code == SESSION_NOT_FOUND
            else str(exc)
        )
        return
    clear_estimate_state()
    last = detail["estimates"][-1]
    workspace = st.session_state.workspaces.get(session_id)
    st.session_state.session_id = session_id
    st.session_state.session_error = None
    st.session_state.project_metadata = detail["project_metadata"]
    st.session_state.turn_number = detail["turn_number"]
    st.session_state.conversation = detail["conversation"]
    st.session_state.llm_history = history_from_detail(detail)
    st.session_state.result = last
    st.session_state.submitted_request = detail["options"]
    # The edits the user left in the editor, or the backend's estimate if there are none
    st.session_state.draft = (
        workspace["draft"]
        if workspace
        else initial_draft(last["estimation_output_data"])
    )
    st.session_state.team_settings = (
        workspace["team_settings"]
        if workspace
        else team_settings(last["estimation_output_data"])
    )
    # New widgets for the follow-up form
    st.session_state.followup_round = 0
    st.session_state.screen = ESTIMATE


def request_estimate() -> None:
    # Runs before the rerun, so the submit button is already disabled while the call runs
    st.session_state.estimate_requested = True
    st.session_state.estimate_error = None
    st.session_state.estimate_notice = None


def record_metadata(response: dict) -> None:
    if entry := history_entry(response):
        st.session_state.llm_history.append(entry)


def toggle_metadata() -> None:
    # Runs before the rerun, so the button's label and the panel change together
    st.session_state.show_metadata = not st.session_state.show_metadata


def show_metadata_panel(history: list[dict]) -> None:
    st.title("Metadata", anchor=False)
    entries = step_entries(history, ESTIMATION)
    if not entries:
        return
    st.header("Estimation step", anchor=False)
    st.markdown("**Step totals**")
    st.markdown(markdown_table(totals(entries)))
    for number, entry in enumerate(entries, 1):
        # The key keeps an expander open when a new estimate changes the page
        with st.expander(f"Estimate {number}", key=f"metadata_estimation_{number}"):
            st.markdown(
                markdown_table(
                    [
                        ("Source", format_source(entry["source"])),
                        ("Prompt version", format_text(entry["prompt_version"])),
                        ("Model", format_text(entry["model"])),
                        ("Provider", format_text(entry["provider"])),
                    ]
                )
            )
            calls = entry["llm_calls"]
            if not calls:
                # A cache hit: nothing was called, so there are no call details
                st.caption("No LLM call: the estimate was served from the cache.")
            for attempt, call in enumerate(calls, 1):
                # Expanders cannot be nested, so each attempt is a plain block
                prefix = f"Attempt {attempt}: " if len(calls) > 1 else ""
                st.markdown(f"**{prefix}{attempt_title(call)}**")
                for section, rows in call_sections(call):
                    st.caption(section)
                    st.markdown(markdown_table(rows))


def with_id(phase: dict) -> dict:
    # Keys the phase's widgets, so their edits stay with it when another is deleted
    return {**phase, "id": uuid4().hex}


def empty_costs() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "description": pd.Series(dtype="str"),
            "amount": pd.Series(dtype="float"),
        }
    )


def initial_draft(data: dict) -> dict:
    """The editor's starting values, from the backend's estimate."""
    return {
        "phases": [with_id(phase) for phase in phase_sections(data)],
        "costs": empty_costs(),
        "contingency_percent": float(data["contingency"]["percent"]),
        "min_weeks": data["duration"]["min_weeks"],
        "max_weeks": data["duration"]["max_weeks"],
    }


def start_editing() -> None:
    # Runs before the rerun. The editor's widgets start from the draft, which holds what
    # the user last had in them.
    draft = st.session_state.draft
    st.session_state.phases = [dict(phase) for phase in draft["phases"]]
    st.session_state.costs = draft["costs"]
    st.session_state.contingency_percent = draft["contingency_percent"]
    st.session_state.min_weeks = draft["min_weeks"]
    st.session_state.max_weeks = draft["max_weeks"]
    st.session_state.screen = EDIT


def generate_estimate(followup: bool = False) -> None:
    """Send the next message of the conversation. On success, open the estimate; on
    failure, show why.

    The message comes from the form, or, with `followup`, from the form of the estimate
    page. A follow-up keeps the choices of the estimate it continues.
    """
    if followup:
        round_ = st.session_state.followup_round
        text_key, files_key = f"followup_text_{round_}", f"followup_files_{round_}"
        options = st.session_state.submitted_request
    else:
        text_key, files_key = "description", "attachments"
        options = st.session_state
    description = st.session_state.get(text_key, "")
    files = st.session_state.get(files_key) or []
    # The same rule as the backend, so an empty turn does not cost a call
    if not description.strip() and not files:
        st.session_state.estimate_error = "Write a message, attach a file, or both."
        st.session_state.estimate_requested = False
        # A rerun draws the submit button enabled again; the error stays in the state
        st.rerun()
    if st.session_state.session_id is None:
        # ensure_session() could not open one on this run, and its warning is on screen
        st.session_state.estimate_error = (
            "There is no conversation with the backend yet. Try again in a moment."
        )
        st.session_state.estimate_requested = False
        # A rerun draws the submit button enabled again; the error stays in the state
        st.rerun()
    try:
        with st.spinner("Generating the estimate..."):
            result = create_session_estimate(
                API_BASE_URL,
                session_id=st.session_state.session_id,
                transcript=description,
                project_type=options["project_type"],
                detail_level=options["detail_level"],
                output_format=options["output_format"],
                attachments=[(f.name, f.getvalue(), f.type) for f in files],
                api_key=BACKEND_API_KEY,
            )
    except ApiClientError as exc:
        if exc.code == SESSION_NOT_FOUND:
            # The backend forgot the conversation, for example after a restart. Its
            # history and metadata are gone.
            if st.session_state.result is None:
                # On the form: the rerun opens a new session (ensure_session)
                reset_session_state()
                st.session_state.estimate_error = (
                    "The conversation was lost, for example after a backend restart. "
                    "A new one was started: send your message again."
                )
            else:
                # An estimate of a lost session cannot be continued: back to the list
                clear_estimate_state()
                reset_session_state()
                st.session_state.screen = HOME
                st.session_state.home_notice = (
                    "The conversation was lost, for example after a backend restart. "
                    "Start a new estimation."
                )
        else:
            st.session_state.estimate_error = str(exc)
        st.session_state.estimate_requested = False
        # A rerun draws the submit button enabled again; the error stays in the state
        st.rerun()
    record_metadata(result)
    st.session_state.project_metadata = result.get("project_metadata") or {}
    st.session_state.turn_number = result.get("turn_number", 0)
    if result.get("status") == "out_of_scope":
        # Stay on this page, with the text kept, so the user can add detail
        st.session_state.estimate_notice = result["estimation"]
        st.session_state.estimate_requested = False
        st.rerun()
    data = result["estimation_output_data"]
    st.session_state.result = result
    st.session_state.submitted_request = {
        "project_type": options["project_type"],
        "output_format": options["output_format"],
        "detail_level": options["detail_level"],
    }
    st.session_state.conversation.append(
        {"text": description, "attachments": [f.name for f in files]}
    )
    # Empty widgets for the next follow-up
    st.session_state.followup_round += 1
    st.session_state.draft = initial_draft(data)
    st.session_state.team_settings = team_settings(data)
    st.session_state.screen = ESTIMATE
    st.session_state.estimate_requested = False
    st.rerun()


def add_phase() -> None:
    st.session_state.phases.append(with_id(empty_phase()))


def delete_phase(phase_id: str) -> None:
    st.session_state.phases = [
        phase for phase in st.session_state.phases if phase["id"] != phase_id
    ]


@st.dialog("Delete this phase?")
def confirm_phase_deletion(phase_id: str, name: str) -> None:
    # As plain text, so Markdown characters in the name are shown as typed
    st.text(name.strip() or "New phase")
    st.write("This deletes the phase and all its tasks. You can't undo it.")
    cancel, delete = st.columns(2)
    # A click in a dialog reruns only the dialog. st.rerun() reruns the whole app,
    # which closes it.
    if cancel.button("Cancel", width="stretch"):
        st.rerun()
    if delete.button("Delete phase", type="primary", width="stretch"):
        delete_phase(phase_id)
        st.rerun()


def show_phase(phase: dict) -> dict:
    """Show one phase and return its edited name and task rows."""
    # Filled after the name input, so the header shows the name as just edited
    title, action = st.columns([12, 1], vertical_alignment="center")
    header = title.empty()
    delete_clicked = action.button(
        "",
        icon=":material/delete:",
        help="Delete phase",
        key=f"delete_phase_{phase['id']}",
    )
    name = st.text_input(
        "Phase name", value=phase["name"], key=f"phase_name_{phase['id']}"
    )
    header.subheader(name.strip() or "New phase", anchor=False)
    if delete_clicked:
        confirm_phase_deletion(phase["id"], name)
    rows = st.data_editor(
        phase["rows"],
        key=f"phase_tasks_{phase['id']}",
        num_rows="dynamic",
        width="stretch",
        # Empty cells in a new row, instead of "None"
        placeholder="",
        column_config={
            "task": st.column_config.TextColumn("Task", width="medium"),
            "role": st.column_config.SelectboxColumn(
                "Role", options=list(ROLES), width="medium"
            ),
            "hours": st.column_config.NumberColumn(
                "Hours", min_value=0.0, width="small"
            ),
        },
    )
    # Read-only: the model's assumptions for this phase's hours. Shown as plain text,
    # because they come from the model.
    if phase.get("assumptions"):
        st.caption("Assumptions this phase depends on")
        for assumption in phase["assumptions"]:
            st.text(f"• {assumption}")
    return {"name": name, "rows": rows}


def show_team(roles: list[str]) -> dict:
    """The inputs of each role in use. Returns where to write each role's hours."""
    if not roles:
        st.caption("Assign a role to a task to build the team.")
        return {}
    widths = [2.4, 0.8, 2.9, 1.4, 1.8]
    for column, title in zip(
        st.columns(widths),
        ("Role", "Hours", "Rate (USD/hour)", "People", "Time"),
        strict=True,
    ):
        column.markdown(f"**{title}**")
    hours = {}
    for role in roles:
        settings = st.session_state.team_settings.setdefault(role, default_member())
        keys = {name: f"team_{name}_{role}" for name in ("rate", "count", "time")}
        # Restores the values of a widget that Streamlit forgot
        st.session_state.setdefault(keys["rate"], settings["rate"])
        st.session_state.setdefault(keys["count"], settings["count"])
        st.session_state.setdefault(
            keys["time"], "Part-time" if settings["part_time"] else "Full-time"
        )
        name, hours_cell, rate, count, time = st.columns(
            widths, vertical_alignment="center"
        )
        name.text(role)
        hours[role] = hours_cell.empty()
        # value=None lets a number stay empty. The key holds the current value.
        settings["rate"] = rate.number_input(
            f"{role}: hourly rate in USD",
            min_value=0.0,
            value=None,
            format="%.2f",
            placeholder="Set rate",
            key=keys["rate"],
            label_visibility="collapsed",
        )
        settings["count"] = count.number_input(
            f"{role}: people",
            min_value=1,
            step=1,
            value=None,
            key=keys["count"],
            label_visibility="collapsed",
        )
        settings["part_time"] = (
            time.selectbox(
                f"{role}: full-time or part-time",
                ("Full-time", "Part-time"),
                key=keys["time"],
                label_visibility="collapsed",
            )
            == "Part-time"
        )
    return hours


def show_price(price: dict) -> None:
    if price["missing_rates"]:
        st.warning(
            "The price is incomplete. Set the hourly rate for: "
            f"{', '.join(price['missing_rates'])}."
        )

    def amount(value) -> str:
        return "Incomplete" if value is None else format_usd(value)

    left, right = st.columns(2)
    left.metric("Labor", amount(price["labor"]))
    right.metric("Contingency", amount(price["contingency"]))
    left.metric("Other costs", amount(price["other"]))
    right.metric("Total", amount(price["total"]))


def show_view(result: dict) -> None:
    """The estimate in the format the user chose, above the editor. It is built from the
    backend's reply, so it does not change when the editor's values do."""
    fmt = result["output_format"]
    data = result["estimation_output_data"]
    if fmt == "narrative":
        st.caption(f"Detail level: {DETAIL_LEVELS[result['detail_level']]}")
        # The backend writes this text in Markdown, from the structured estimate
        st.markdown(result["estimation"])
        return
    if fmt == "phases_table":
        st.subheader("Phases", anchor=False)
        rows = phases_table_rows(data)
    else:
        st.subheader("Line items", anchor=False)
        rows = line_item_rows(data)
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def show_estimate_editor(data: dict) -> None:
    """Show the estimate as editable fields, with the download of the edited version."""
    st.caption(
        "Edit any cell. Add rows at the bottom of a table, or select rows to delete them. "
        "Your edits are kept when you go back to the estimate."
    )

    # Each widget gets the same starting data on every run and returns it with the
    # user's changes. Passing the changes back as its input would reset the widget.
    st.subheader("Phases and Tasks", anchor=False)
    phases = [show_phase(phase) for phase in st.session_state.phases]
    st.button(
        "Add phase",
        icon=":material/add:",
        type="primary",
        width="stretch",
        on_click=add_phase,
    )

    # The totals depend on every input below, so their places are filled at the end
    st.subheader("Team", anchor=False)
    team_hours = show_team(assigned_roles(phases))

    st.subheader("Contingency", anchor=False)
    # The starting values are in session state (see start_editing), not in value=
    percent = st.number_input(
        "Percentage of the task hours",
        min_value=0.0,
        max_value=100.0,
        step=1.0,
        key="contingency_percent",
    )
    # As plain text: it comes from the model
    st.text(data["contingency"]["reason"])
    contingency_summary = st.empty()

    st.subheader("Other Costs", anchor=False)
    st.caption(
        "Licences, infrastructure and so on. Enter each cost's total for the project."
    )
    costs = st.data_editor(
        st.session_state.costs,
        key="cost_editor",
        num_rows="dynamic",
        width="stretch",
        hide_index=True,
        placeholder="",
        column_config={
            "description": st.column_config.TextColumn("Description", width="large"),
            "amount": st.column_config.NumberColumn(
                "Amount (USD)", min_value=0.0, format="%.2f"
            ),
        },
    )

    st.subheader("Time", anchor=False)
    left, right = st.columns(2)
    min_weeks = left.number_input("Minimum weeks", min_value=1, step=1, key="min_weeks")
    max_weeks = right.number_input(
        "Maximum weeks", min_value=1, step=1, key="max_weeks"
    )
    st.caption(
        "The weeks are the model's suggestion for its team. They don't change when you "
        "edit the team or the hours, so check them against the capacity below."
    )

    edited, errors = build_estimate(
        phases,
        st.session_state.team_settings,
        min_weeks,
        max_weeks,
        {"percent": percent, "reason": data["contingency"]["reason"]},
        costs.to_dict("records"),
    )
    for member in edited["team"]:
        team_hours[member["role"]].text(format_hours(member["hours"]))
    contingency_summary.markdown(
        f"**{format_hours(edited['contingency_hours'])} hours** of contingency"
    )

    # No range to show while the week values are invalid
    weeks_valid = min_weeks is not None and max_weeks is not None
    weeks_valid = weeks_valid and min_weeks <= max_weeks
    task_column, total_column, weeks_column = st.columns(3)
    task_column.metric("Task hours", format_hours(edited["task_hours"]))
    total_column.metric("Total hours", format_hours(edited["total_hours"]))
    weeks_column.metric(
        "Total weeks", format_weeks(edited["duration"]) if weeks_valid else "—"
    )
    if edited["capacity"]:
        weeks, role = edited["capacity"]
        needed = (
            f"The team needs at least {weeks} {'week' if weeks == 1 else 'weeks'} "
            f"(busiest role: {role})"
        )
        if weeks_valid and max_weeks < weeks:
            st.warning(f"{needed}, which is more than your maximum of {max_weeks}.")
        else:
            st.caption(f"{needed}.")
        st.caption(
            f"Counted at {FULL_TIME_WEEKLY_HOURS} hours a week full-time and "
            f"{PART_TIME_WEEKLY_HOURS} part-time, with contingency. It ignores task "
            "dependencies, meetings and holidays."
        )

    st.subheader("Price", anchor=False)
    if errors:
        # A price without the invalid rows would look complete
        st.error(
            "Fix these to see the price and download the estimate:\n\n"
            + "\n".join(f"- {error}" for error in errors)
        )
    else:
        show_price(edited["price"])
    st.download_button(
        "Download .md",
        data="" if errors else to_markdown(edited),
        file_name="estimate.md",
        mime="text/markdown",
        # The theme's accent color (red)
        type="primary",
        disabled=bool(errors),
        # A rerun is not needed to download
        on_click="ignore",
    )

    # Saved now, because the widgets above are forgotten once the estimate page is shown
    st.session_state.draft = {
        "phases": [
            {**phase, **shown}
            for phase, shown in zip(st.session_state.phases, phases, strict=True)
        ],
        "costs": costs,
        "contingency_percent": percent,
        "min_weeks": min_weeks,
        "max_weeks": max_weeks,
    }


def show_home() -> None:
    st.title("Software Estimator")
    st.write(
        "Describe a software project and get an estimate you can edit, price and "
        "download as Markdown."
    )
    st.button(
        "New estimation",
        type="primary",
        icon=":material/add:",
        on_click=start_new_estimation,
        help="Starts a new conversation. The ones below stay available.",
    )
    if st.session_state.home_notice:
        st.warning(st.session_state.home_notice)
    try:
        rows = list_sessions(API_BASE_URL, api_key=BACKEND_API_KEY)
    except ApiClientError as exc:
        st.warning(f"Could not load your sessions. {exc}", icon=":material/warning:")
        return
    if not rows:
        return
    st.subheader("Active sessions", anchor=False)
    for row in rows:
        with st.container(border=True):
            text, action = st.columns([4, 1], vertical_alignment="center")
            # From the user or the model, so it is escaped
            text.markdown(f"**{escape_markdown(session_title(row))}**")
            text.caption(session_caption(row))
            action.button(
                "Open",
                key=f"open_{row['session_id']}",
                icon=":material/arrow_forward:",
                on_click=open_session,
                args=(row["session_id"],),
            )


def show_form() -> None:
    st.title("Software Estimator")
    st.button("Back", icon=":material/arrow_back:", on_click=go_home)
    ensure_session()
    if st.session_state.session_error:
        st.warning(
            f"Could not start a conversation. {st.session_state.session_error}",
            icon=":material/warning:",
        )
    st.subheader("New estimation", anchor=False)
    # Above the form: a widget inside a form only reaches the app on submit, and the
    # detail level below depends on this choice
    st.radio(
        "Output format",
        list(OUTPUT_FORMATS),
        format_func=OUTPUT_FORMATS.get,
        horizontal=True,
        key="output_format",
        help="How the estimate is shown above the editable table.",
    )
    with st.form("estimate_form"):
        st.text_area(
            "Transcript",
            key="description",
            height=220,
            max_chars=DESCRIPTION_MAX,
            help=(
                f"Up to {DESCRIPTION_MAX} characters. Describe the scope, the stack, "
                "the integrations and any deadline. Optional if you attach a file. You can "
                "add more information from the estimate page."
            ),
        )
        st.file_uploader(
            "Attachments (optional)",
            type=["pdf", "docx"],
            accept_multiple_files=True,
            key="attachments",
            help="PDF or Word files. Their text is added to the transcript. Optional if you write a message.",
        )
        left, right = st.columns(2)
        left.selectbox(
            "Project type",
            list(PROJECT_TYPES),
            format_func=PROJECT_TYPES.get,
            key="project_type",
        )
        if st.session_state.output_format == "narrative":
            right.selectbox(
                "Detail level",
                list(DETAIL_LEVELS),
                format_func=DETAIL_LEVELS.get,
                key="detail_level",
                help="How much the narrative says. The other formats always show all of it.",
            )
        st.form_submit_button(
            "Generate estimate",
            type="primary",
            on_click=request_estimate,
            disabled=st.session_state.estimate_requested,
        )
    if st.session_state.estimate_requested:
        generate_estimate()
    if st.session_state.estimate_error:
        st.error(st.session_state.estimate_error)
    if st.session_state.estimate_notice:
        st.warning(st.session_state.estimate_notice)


def show_actions(back: bool = True) -> None:
    """The buttons above an estimate, on its page and on the editable page. The editable
    page draws its own way back to the list, after the editor (see show_edit_page)."""
    if back:
        st.button(
            "Back to sessions",
            icon=":material/arrow_back:",
            on_click=go_home,
            help="Your edits are kept. You can open this session again from the list.",
        )
    history = st.session_state.llm_history
    if history:
        st.button(
            "Hide metadata" if st.session_state.show_metadata else "Show metadata",
            icon=":material/analytics:",
            on_click=toggle_metadata,
        )
        if st.session_state.show_metadata:
            with st.sidebar:
                show_metadata_panel(history)


def show_project_metadata() -> None:
    """What the conversation knows about the project, as tags above the estimate. These
    are facts inferred from what the user wrote, apart from the call metadata of the
    sidebar. The text comes from the model, so it is escaped."""
    metadata = st.session_state.project_metadata
    tags = project_metadata_tags(metadata)
    scope = agreed_scope(metadata)
    if not tags and not scope:
        return
    st.caption("What we know about the project")
    if tags:
        st.markdown(" ".join(f":blue-badge[{escape_markdown(tag)}]" for tag in tags))
    if scope:
        st.markdown(f"**Agreed scope:** {escape_markdown(scope)}")


def show_request(request: dict) -> None:
    """The choices of the estimate as tags, and everything the user has sent in this
    conversation, oldest first, each message as a quote."""
    st.markdown(" ".join(f":gray-badge[{tag}]" for tag in request_tags(request)))
    turns = st.session_state.conversation
    for number, turn in enumerate(turns, 1):
        if len(turns) > 1:
            st.caption(f"Message {number}")
        if turn["text"].strip():
            st.markdown(quote_markdown(turn["text"]))
        if turn["attachments"]:
            st.caption("Attachments: " + ", ".join(turn["attachments"]))


def show_followup_form() -> None:
    """Adds to the conversation from the estimate page: more text or files, sent as the
    next turn. The backend remembers the earlier turns, so only the new information is
    needed."""
    round_ = st.session_state.followup_round
    st.subheader("Add more information", anchor=False)
    with st.form("followup_form"):
        st.text_area(
            "Message",
            key=f"followup_text_{round_}",
            height=140,
            max_chars=DESCRIPTION_MAX,
            help=(
                f"Up to {DESCRIPTION_MAX} characters. Say what changed or what was "
                "missing. Optional if you attach a file. The earlier messages are "
                "remembered."
            ),
        )
        st.file_uploader(
            "Attachments (optional)",
            type=["pdf", "docx"],
            accept_multiple_files=True,
            key=f"followup_files_{round_}",
            help="PDF or Word files. Their text is added to the message. Optional if you write a message.",
        )
        st.form_submit_button(
            "Update estimate",
            type="primary",
            on_click=request_estimate,
            disabled=st.session_state.estimate_requested,
        )
    st.caption("A new estimate replaces this one and discards your edits to it.")
    if st.session_state.estimate_requested:
        generate_estimate(followup=True)
    if st.session_state.estimate_error:
        st.error(st.session_state.estimate_error)
    if st.session_state.estimate_notice:
        st.warning(st.session_state.estimate_notice)


def show_conversation(followup_form: bool) -> None:
    """The left column of the estimate and the editor: the actions, what we know about the
    project and the messages. The form to add to them is only on the estimate page,
    because sending it replaces the estimate and discards what the editor holds."""
    show_actions(back=followup_form)
    show_project_metadata()
    st.subheader("Conversation", anchor=False)
    show_request(st.session_state.submitted_request)
    if followup_form:
        show_followup_form()


def show_estimate_page() -> None:
    """Two columns: the conversation on the left and the estimate on the right."""
    conversation, estimate = st.columns([2, 3], gap="large")
    with conversation:
        show_conversation(followup_form=True)
    with estimate:
        st.title("Proposed Estimation", anchor=False)
        show_view(st.session_state.result)
        st.button(
            "Edit full estimation",
            icon=":material/edit:",
            type="primary",
            on_click=start_editing,
            help="Opens the editable estimate. Your edits are kept until you start a new one.",
        )


def show_edit_page() -> None:
    """The same two columns, with the editable estimate on the right."""
    conversation, editor = st.columns([2, 3], gap="large")
    with conversation:
        show_conversation(followup_form=False)
    with editor:
        # The Back button sits at the top, but it is drawn after the editor. Its click is
        # read in the same run as the editor's values, so the last edits are saved before
        # the page changes.
        back = st.container()
        st.title("Editable Estimation", anchor=False)
        show_estimate_editor(st.session_state.result["estimation_output_data"])
        with back:
            back_to_estimate, back_to_sessions = st.columns(2)
            if back_to_estimate.button(
                "Back to estimate", icon=":material/arrow_back:", width="stretch"
            ):
                st.session_state.screen = ESTIMATE
                st.rerun()
            if back_to_sessions.button(
                "Back to sessions", icon=":material/list:", width="stretch"
            ):
                go_home()
                st.rerun()


if st.session_state.screen in (HOME, FORM):
    # Side columns keep the single-column screens at a readable width
    _, centered, _ = st.columns([1, 2, 1])
    with centered:
        if st.session_state.screen == HOME:
            show_home()
        else:
            show_form()
elif st.session_state.screen == ESTIMATE:
    show_estimate_page()
else:
    show_edit_page()
