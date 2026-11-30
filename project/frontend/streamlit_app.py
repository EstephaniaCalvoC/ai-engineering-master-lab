"""Streaming refinement chat, followed by an editable estimate."""

import os
from pathlib import Path
from uuid import uuid4

import streamlit as st
from dotenv import load_dotenv

from api_client import ChatClientError, ChatStream, create_estimate
from estimate import (
    build_estimate,
    empty_phase,
    format_hours,
    format_weeks,
    phase_sections,
    team_rows,
    to_markdown,
)

load_dotenv(Path(__file__).with_name(".env"))
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8001")
# Secret: never show it, log it or put it in st.session_state
BACKEND_API_KEY = os.getenv("BACKEND_API_KEY", "").strip()

st.set_page_config(page_title="Software Estimator")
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
st.session_state.setdefault("estimate_requested", False)
st.session_state.setdefault("estimate_error", None)


def request_estimate() -> None:
    # Runs before the rerun, so the button is already disabled while the call runs
    st.session_state.estimate_requested = True
    st.session_state.estimate_error = None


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
        st.session_state.estimate = result["estimation_output_data"]
        st.session_state.phases = [
            with_id(phase) for phase in phase_sections(st.session_state.estimate)
        ]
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
            "task": st.column_config.TextColumn("Task", width="large"),
            "hours": st.column_config.NumberColumn("Hours", min_value=0.0),
        },
    )
    return {"name": name, "rows": rows}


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

    st.header("Team", anchor=False)
    team = st.data_editor(
        team_rows(data),
        key="team_editor",
        num_rows="dynamic",
        width="stretch",
        # Empty cells in a new row, instead of "None"
        placeholder="",
        column_config={
            "role": st.column_config.TextColumn("Role", width="large"),
            "count": st.column_config.NumberColumn("Count", min_value=1, step=1),
            "part_time": st.column_config.CheckboxColumn("Part-time", default=False),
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

    edited, errors = build_estimate(phases, team, min_weeks, max_weeks)
    left, right = st.columns(2)
    left.metric("Total hours", format_hours(edited["total_hours"]))
    # No range to show while the week values are invalid
    weeks_valid = min_weeks is not None and max_weeks is not None
    weeks_valid = weeks_valid and min_weeks <= max_weeks
    right.metric(
        "Total weeks", format_weeks(edited["duration"]) if weeks_valid else "—"
    )
    if errors:
        st.error(
            "Fix these to download the estimate:\n\n"
            + "\n".join(f"- {error}" for error in errors)
        )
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

if st.session_state.context_ready:
    placeholder = "The project context is ready. Reload the page to start over."
elif st.session_state.session_id:
    placeholder = "Answer the questions"
else:
    placeholder = "Paste a meeting transcript"

if prompt := st.chat_input(placeholder, disabled=st.session_state.context_ready):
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
            st.session_state.session_id = stream.final["session_id"]
            st.session_state.context_ready = stream.final["status"] == "context"
    # Redraws the input with the placeholder for the new state
    st.rerun()
