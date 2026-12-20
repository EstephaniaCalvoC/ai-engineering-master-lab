"""The list of sessions and what is needed to open one again. No Streamlit code, so it can
be tested alone.

A row is what the backend lists for a session: {"session_id", "project_name",
"first_message", "turn_number", "updated_at", ...}. The text comes from the user or the
model, so the caller escapes it before showing it as Markdown.
"""

from datetime import datetime

from metadata import history_entry

UNTITLED = "Untitled estimate"


def session_title(row: dict) -> str:
    """The inferred project name, else the start of the first message."""
    name = (row.get("project_name") or "").strip()
    first = (row.get("first_message") or "").strip()
    return name or first or UNTITLED


def session_caption(row: dict) -> str:
    """How many messages the session has and when it was last worked on."""
    turns = row.get("turn_number", 0)
    parts = [f"{turns} {'message' if turns == 1 else 'messages'}"]
    try:
        updated = datetime.fromisoformat(row["updated_at"])
        parts.append(f"updated {updated.astimezone():%Y-%m-%d %H:%M}")
    except (KeyError, TypeError, ValueError):
        pass
    return " · ".join(parts)


def history_from_detail(detail: dict) -> list[dict]:
    """The entries of the metadata panel, one for each saved turn, oldest first."""
    entries = (history_entry(reply) for reply in detail["estimates"])
    return [entry for entry in entries if entry is not None]
