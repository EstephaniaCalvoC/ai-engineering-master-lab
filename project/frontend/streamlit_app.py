"""Streaming refinement chat, followed by an editable estimate."""

import os
from pathlib import Path
from uuid import uuid4

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from api_client import ChatClientError, ChatStream, create_estimate
from estimate import (
    ROLES,
    assigned_roles,
    build_estimate,
    default_member,
    empty_phase,
    format_hours,
    format_weeks,
    phase_sections,
    team_settings,
    to_markdown,
)
from metadata import (
    ESTIMATION,
    REFINEMENT,
    STEPS,
    attempt_title,
    call_sections,
    history_entry,
    markdown_table,
    step_entries,
    totals,
)
from pricing import FULL_TIME_WEEKLY_HOURS, PART_TIME_WEEKLY_HOURS, format_usd

load_dotenv(Path(__file__).with_name(".env"))
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8001")
# Secret: never show it, log it or put it in st.session_state
BACKEND_API_KEY = os.getenv("BACKEND_API_KEY", "").strip()

# "locked" removes Streamlit's own collapse control on desktop, so only our button shows
# and hides the sidebar. With both, a collapsed sidebar stayed collapsed after our button
# showed it again.
st.set_page_config(page_title="Software Estimator", initial_sidebar_state="locked")
st.title("Software Estimator")

# The backend only accepts printable ASCII keys, and other text cannot go in a header
if not (
    BACKEND_API_KEY and BACKEND_API_KEY.isascii() and BACKEND_API_KEY.isprintable()
):
    st.error(
        "BACKEND_API_KEY is missing or invalid. Set it to the backend's key and "
        "restart the app."
    )
    st.stop()

# messages: what is shown on screen. The backend keeps the conversation itself, under
# session_id, which is None until the first reply arrives.
st.session_state.setdefault("messages", [])
st.session_state.setdefault("session_id", None)
st.session_state.setdefault("context_ready", False)
# The backend's estimate, kept as received. The editor's widgets hold the user's changes.
st.session_state.setdefault("estimate", None)
# The editor's starting phases: the estimate's, then the ones the user adds
st.session_state.setdefault("phases", [])
# The rate, people and part-time of each role. Kept apart from the widgets, because
# Streamlit forgets a widget's value when it is not drawn, as when a role has no tasks.
st.session_state.setdefault("team_settings", {})
st.session_state.setdefault("estimate_requested", False)
st.session_state.setdefault("estimate_error", None)
# One entry for each successful call to the backend, for the metadata panel
st.session_state.setdefault("llm_history", [])
st.session_state.setdefault("show_metadata", False)


def request_estimate() -> None:
    # Runs before the rerun, so the button is already disabled while the call runs
    st.session_state.estimate_requested = True
    st.session_state.estimate_error = None


def record_metadata(step: str, response: dict) -> None:
    if entry := history_entry(step, response):
        st.session_state.llm_history.append(entry)


def toggle_metadata() -> None:
    # Runs before the rerun, so the button's label and the panel change together
    st.session_state.show_metadata = not st.session_state.show_metadata


def show_metadata_panel(history: list[dict]) -> None:
    st.title("Metadata", anchor=False)
    for step, title in STEPS:
        entries = step_entries(history, step)
        if not entries:
            continue
        st.header(title, anchor=False)
        st.markdown("**Step totals**")
        st.markdown(markdown_table(totals(entries)))
        for number, entry in enumerate(entries, 1):
            calls = entry["llm_calls"]
            # The key keeps an expander open when a new call changes the page
            with st.expander(f"Call {number}", key=f"metadata_{step}_{number}"):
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


def generate_estimate() -> None:
    try:
        with st.spinner("Generating the estimate..."):
            result = create_estimate(
                API_BASE_URL,
                st.session_state.last_final["project_context"],
                api_key=BACKEND_API_KEY,
            )
    except ChatClientError as exc:
        st.session_state.estimate_error = str(exc)
    else:
        record_metadata(ESTIMATION, result)
        st.session_state.estimate = result["estimation_output_data"]
        st.session_state.phases = [
            with_id(phase) for phase in phase_sections(st.session_state.estimate)
        ]
        st.session_state.team_settings = team_settings(st.session_state.estimate)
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


def show_estimate_editor(data: dict) -> None:
    """Show the estimate as editable fields, with the download of the edited version."""
    st.title("Proposed Estimation", anchor=False)
    st.caption(
        "Edit any cell. Add rows at the bottom of a table, or select rows to delete them."
    )

    # Each widget gets the same starting data on every run and returns it with the
    # user's changes. Passing the changes back as its input would reset the widget.
    st.header("Phases and Tasks", anchor=False)
    phases = [show_phase(phase) for phase in st.session_state.phases]
    st.button(
        "Add phase",
        icon=":material/add:",
        type="primary",
        width="stretch",
        on_click=add_phase,
    )

    # The totals depend on every input below, so their places are filled at the end
    st.header("Team", anchor=False)
    team_hours = show_team(assigned_roles(phases))

    st.header("Contingency", anchor=False)
    percent = st.number_input(
        "Percentage of the task hours",
        min_value=0.0,
        max_value=100.0,
        step=1.0,
        value=float(data["contingency"]["percent"]),
        key="contingency_percent",
    )
    # As plain text: it comes from the model
    st.text(data["contingency"]["reason"])
    contingency_summary = st.empty()

    st.header("Other Costs", anchor=False)
    st.caption(
        "Licences, infrastructure and so on. Enter each cost's total for the project."
    )
    costs = st.data_editor(
        pd.DataFrame(
            {
                "description": pd.Series(dtype="str"),
                "amount": pd.Series(dtype="float"),
            }
        ),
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

    st.header("Time", anchor=False)
    left, right = st.columns(2)
    min_weeks = left.number_input(
        "Minimum weeks",
        min_value=1,
        step=1,
        value=data["duration"]["min_weeks"],
        key="min_weeks",
    )
    max_weeks = right.number_input(
        "Maximum weeks",
        min_value=1,
        step=1,
        value=data["duration"]["max_weeks"],
        key="max_weeks",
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

    st.header("Price", anchor=False)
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


if st.session_state.context_ready:
    placeholder = "The project context is ready. Reload the page to start over."
elif st.session_state.session_id:
    placeholder = "Answer the questions"
else:
    placeholder = "Paste a meeting transcript"

# Read first, so the metadata button knows whether a call is about to start. The input
# stays pinned to the bottom of the page.
prompt = st.chat_input(placeholder, disabled=st.session_state.context_ready)

# Drawn before any call, so both are up to date while the call runs
if st.session_state.llm_history:
    st.button(
        "Hide metadata" if st.session_state.show_metadata else "Show metadata",
        key="toggle_metadata",
        icon=":material/analytics:",
        on_click=toggle_metadata,
        # A click reruns the script, which would interrupt the call that is running
        disabled=bool(prompt) or st.session_state.estimate_requested,
    )
    if st.session_state.show_metadata:
        with st.sidebar:
            show_metadata_panel(st.session_state.llm_history)

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        if message.get("is_error"):
            st.error(message["content"])
        else:
            st.markdown(message["content"])

if st.session_state.context_ready:
    if st.session_state.estimate is not None:
        # No generate button once there is an estimate, so the edits cannot be replaced
        show_estimate_editor(st.session_state.estimate)
    else:
        if st.session_state.estimate_error:
            st.error(st.session_state.estimate_error)
        st.button(
            "Generate estimate",
            type="primary",
            on_click=request_estimate,
            disabled=st.session_state.estimate_requested,
        )
        if st.session_state.estimate_requested:
            generate_estimate()

if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    stream = ChatStream(
        API_BASE_URL, prompt, st.session_state.session_id, api_key=BACKEND_API_KEY
    )

    with st.chat_message("assistant"):
        try:
            reply = st.write_stream(stream)
        except ChatClientError as exc:
            # The backend saved nothing, so the same message can be sent again
            error = str(exc)
            if exc.code in ("session_not_found", "session_closed"):
                st.session_state.session_id = None
                error += " Paste the transcript again."
            st.error(error)
            st.session_state.messages.append(
                {"role": "assistant", "content": error, "is_error": True}
            )
        else:
            st.session_state.messages.append({"role": "assistant", "content": reply})
            st.session_state.last_final = stream.final
            record_metadata(REFINEMENT, stream.final)
            st.session_state.session_id = stream.final["session_id"]
            st.session_state.context_ready = stream.final["status"] == "context"
    # Redraws the input with the placeholder for the new state
    st.rerun()
