"""The Streamlit app, run with Streamlit's AppTest and a fake backend. No network."""

import copy
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import api_client
from api_client import ApiClientError
from estimate import quote_markdown

APP = Path(__file__).parents[1] / "streamlit_app.py"
API_KEY = "test-backend-key-" + "x" * 32
DESCRIPTION = "A booking portal for six clinics with reminders by email and SMS."

ESTIMATE_DATA = {
    "phases": [
        {
            "name": "Design",
            "tasks": [
                {"name": "UI/UX design", "role": "Product designer", "hours": 40},
            ],
            "hours": 40,
            "assumptions": ["The client provides the brand guide"],
        },
        {
            "name": "Development",
            "tasks": [
                {"name": "Backend API", "role": "Backend developer", "hours": 60},
                {"name": "Authentication", "role": "Backend developer", "hours": 20},
            ],
            "hours": 80,
            "assumptions": [],
        },
    ],
    "team": [
        {"role": "Backend developer", "count": 2, "part_time": False},
        {"role": "Product designer", "count": 1, "part_time": True},
    ],
    "duration": {"min_weeks": 6, "max_weeks": 8},
    "contingency": {"percent": 10, "reason": "Unknown integrations"},
}


def make_reply(**fields) -> dict:
    """A reply of POST /api/v1/estimate, as the frontend receives it."""
    call = {
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "outcome": "completed",
        "latency_ms": 900,
    }
    return {
        "estimation": "## Estimate\n\nThe project is estimated at **132 hours**.\n",
        "estimation_output_data": copy.deepcopy(ESTIMATE_DATA),
        "output_format": "narrative",
        "detail_level": "detailed",
        "source": "llm",
        "model": "claude-sonnet-5-5",
        "provider": "anthropic",
        "system_prompt_version": "v1",
        "fallback_used": False,
        "llm_calls": [call],
        **fields,
    }


@pytest.fixture
def backend(monkeypatch):
    """A fake backend. `reply` is returned, or `error` raised, for each call."""
    monkeypatch.setenv("BACKEND_API_KEY", API_KEY)
    monkeypatch.setenv("API_BASE_URL", "http://test")
    fake = type("FakeBackend", (), {})()
    fake.calls = []
    fake.reply = make_reply()
    fake.error = None
    fake.session_calls = 0
    fake.session_error = None
    fake.session_id = "11111111-2222-4333-8444-555555555555"
    # What the backend saved: the turns of each session, the latest worked on last
    fake.sessions = {}
    fake.list_error = None
    fake.get_error = None
    fake.get_calls = []

    def create_session(base_url, **kwargs):
        fake.session_calls += 1
        if fake.session_error is not None:
            raise fake.session_error
        return fake.session_id

    def list_sessions(base_url, **kwargs):
        if fake.list_error is not None:
            raise fake.list_error
        return [
            {
                "session_id": session_id,
                "project_name": turns[-1]["reply"]["project_metadata"].get(
                    "project_name"
                ),
                "first_message": turns[0]["text"],
                "turn_number": len(turns),
                "updated_at": "2026-12-20T10:00:00+00:00",
            }
            for session_id, turns in reversed(fake.sessions.items())
        ]

    def get_session(base_url, *, session_id, **kwargs):
        fake.get_calls.append(session_id)
        if fake.get_error is not None:
            raise fake.get_error
        turns = fake.sessions[session_id]
        return {
            "session_id": session_id,
            "project_metadata": turns[-1]["reply"]["project_metadata"],
            "turn_number": len(turns),
            "conversation": [
                {"text": t["text"], "attachments": t["attachments"]} for t in turns
            ],
            "options": turns[-1]["options"],
            "estimates": [copy.deepcopy(t["reply"]) for t in turns],
        }

    monkeypatch.setattr(api_client, "list_sessions", list_sessions)
    monkeypatch.setattr(api_client, "get_session", get_session)

    monkeypatch.setattr(api_client, "create_session", create_session)

    def create_session_estimate(base_url, **kwargs):
        fake.calls.append(kwargs)
        if fake.error is not None:
            raise fake.error
        reply = copy.deepcopy(fake.reply)
        reply.setdefault("project_metadata", {})
        reply.setdefault(
            "turn_number", len(fake.sessions.get(kwargs["session_id"], [])) + 1
        )
        # As the backend does: the format comes from the request, and only the narrative
        # keeps the level that was asked for
        reply["output_format"] = kwargs["output_format"]
        reply["detail_level"] = (
            kwargs["detail_level"]
            if kwargs["output_format"] == "narrative"
            else "detailed"
        )
        if reply.get("status") != "out_of_scope":
            turns = fake.sessions.pop(kwargs["session_id"], [])
            turns.append(
                {
                    "text": kwargs["transcript"],
                    "attachments": [name for name, *_ in kwargs["attachments"] or []],
                    "options": {
                        key: kwargs[key]
                        for key in ("project_type", "detail_level", "output_format")
                    },
                    "reply": copy.deepcopy(reply),
                }
            )
            fake.sessions[kwargs["session_id"]] = turns
        return reply

    monkeypatch.setattr(api_client, "create_session_estimate", create_session_estimate)
    return fake


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label == label)


def open_form(at: AppTest) -> None:
    button(at, "New estimation").click().run()


def open_editor(at: AppTest) -> None:
    button(at, "Edit full estimation").click().run()


def phase_name_inputs(at: AppTest) -> list[str]:
    return [t.value for t in at.text_input if t.key and t.key.startswith("phase_name_")]


def submit(at: AppTest, description: str = DESCRIPTION, **fields) -> None:
    """Fill in the form and submit it, as a user does."""
    if "output_format" in fields:
        at.radio(key="output_format").set_value(fields.pop("output_format"))
        at.run()
    for key, value in fields.items():
        at.selectbox(key=key).set_value(value)
    at.text_area(key="description").input(description)
    button(at, "Generate estimate").click().run()


def all_text(at: AppTest) -> list[str]:
    return [e.value for group in (at.markdown, at.caption, at.text) for e in group]


def test_home_leads_to_the_form(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()

    assert [b.label for b in at.button] == ["New estimation"]

    open_form(at)

    assert at.radio(key="output_format").value == "narrative"
    assert len(at.text_area) == 1
    assert not at.exception


def test_detail_level_is_asked_only_for_the_narrative(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    assert at.selectbox(key="detail_level") is not None

    at.radio(key="output_format").set_value("phases_table").run()

    assert "detail_level" not in [s.key for s in at.selectbox]


def test_nothing_to_send_is_not_sent(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at, description="  ")

    assert backend.calls == []
    assert [e.value for e in at.error] == ["Write a message, attach a file, or both."]


def test_a_short_message_is_sent(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at, description="Add SSO")

    assert backend.calls[0]["transcript"] == "Add SSO"


def test_files_alone_are_sent_from_the_form(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    at.file_uploader(key="attachments").set_value(
        [("spec.pdf", b"%PDF-data", "application/pdf")]
    )

    submit(at, description="")

    assert backend.calls[0]["transcript"] == ""
    assert backend.calls[0]["attachments"] == [
        ("spec.pdf", b"%PDF-data", "application/pdf")
    ]
    assert "Attachments: spec.pdf" in all_text(at)


def test_form_values_are_sent_to_the_backend(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at, output_format="line_items", project_type="mobile_app")

    assert backend.calls == [
        {
            "session_id": backend.session_id,
            "transcript": DESCRIPTION,
            "attachments": [],
            "project_type": "mobile_app",
            # Not asked for, so the default is sent: the backend ignores it here
            "detail_level": "detailed",
            "output_format": "line_items",
            "api_key": API_KEY,
        }
    ]
    assert not at.exception


def test_backend_validation_error_is_shown_on_the_form(backend):
    backend.error = ApiClientError(
        "Request failed (422): String should have at most 2000 characters",
        "string_too_long",
    )
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)

    assert [e.value for e in at.error] == [
        "Request failed (422): String should have at most 2000 characters"
    ]
    # Still on the form, so the user can correct the description
    assert len(at.text_area) == 1


def test_phases_table_shows_one_row_per_phase(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at, output_format="phases_table")

    # The view comes first on the page; the editor's own tables follow it
    table = at.dataframe[0]
    assert table.value.to_dict("records") == [
        {"Phase": "Design", "Tasks": 1, "Hours": "40"},
        {"Phase": "Development", "Tasks": 2, "Hours": "80"},
    ]


def test_line_items_show_one_row_per_task(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at, output_format="line_items")

    table = at.dataframe[0]
    assert [row["Task"] for row in table.value.to_dict("records")] == [
        "UI/UX design",
        "Backend API",
        "Authentication",
    ]


def test_narrative_shows_the_backend_text_and_its_level(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at, output_format="narrative", detail_level="summary")

    assert any("estimated at **132 hours**" in m.value for m in at.markdown)
    assert "Detail level: Summary" in [c.value for c in at.caption]


def test_phase_assumptions_are_shown_under_their_phase(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)
    open_editor(at)

    assert "• The client provides the brand guide" in [t.value for t in at.text]


def test_new_estimation_starts_from_an_empty_form(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    assert len(at.session_state["llm_history"]) == 1

    button(at, "Back to sessions").click().run()
    button(at, "New estimation").click().run()

    assert len(at.text_area) == 1
    assert at.text_area(key="description").value == ""
    assert at.session_state["result"] is None
    assert at.session_state["phases"] == []
    assert at.session_state["llm_history"] == []


def test_cache_hit_is_shown_in_the_metadata_panel(backend):
    backend.reply = make_reply(source="cache", llm_calls=[])
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)
    button(at, "Show metadata").click().run()

    sidebar = [element.value for element in at.sidebar.markdown]
    assert any("| Source | Cache |" in text for text in sidebar)
    assert "No LLM call: the estimate was served from the cache." in [
        c.value for c in at.sidebar.caption
    ]


def test_missing_backend_key_stops_the_app(monkeypatch):
    monkeypatch.setenv("BACKEND_API_KEY", "")

    at = AppTest.from_file(str(APP), default_timeout=20).run()

    message = (
        "BACKEND_API_KEY is missing or invalid. Set it to the backend's key and "
        "restart the app."
    )
    assert [e.value for e in at.error] == [message]
    assert not at.button


def test_estimate_page_shows_the_view_and_the_edit_button_only(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)

    assert "Edit full estimation" in [b.label for b in at.button]
    assert phase_name_inputs(at) == []
    assert not at.download_button
    assert not at.data_editor
    assert not at.exception


def test_edit_page_shows_the_full_editable_estimate(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)

    open_editor(at)

    assert at.title[0].value == "Editable Estimation"
    assert phase_name_inputs(at) == ["Design", "Development"]
    assert [b.label for b in at.button if b.label == "Back to estimate"]
    assert [b.label for b in at.download_button] == ["Download .md"]
    assert not at.exception


def test_back_returns_to_the_estimate_view(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    open_editor(at)

    button(at, "Back to estimate").click().run()

    assert at.title[0].value == "Proposed Estimation"
    assert any("estimated at **132 hours**" in m.value for m in at.markdown)
    assert phase_name_inputs(at) == []
    assert not at.exception


def test_edits_are_kept_when_going_back_and_forth(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    open_editor(at)
    design_id = at.session_state["phases"][0]["id"]
    at.text_input(key=f"phase_name_{design_id}").input("Discovery").run()
    at.number_input(key="contingency_percent").set_value(15.0).run()
    at.number_input(key="min_weeks").set_value(4).run()
    at.session_state["cost_editor"] = {
        "edited_rows": {},
        "added_rows": [{"description": "Hosting", "amount": 1200.0}],
        "deleted_rows": [],
    }
    at.run()

    button(at, "Back to estimate").click().run()
    open_editor(at)

    assert phase_name_inputs(at) == ["Discovery", "Development"]
    assert at.number_input(key="contingency_percent").value == 15.0
    assert at.number_input(key="min_weeks").value == 4
    assert at.number_input(key="max_weeks").value == 8
    costs = at.data_editor(key="cost_editor").value
    assert costs.to_dict("records") == [{"description": "Hosting", "amount": 1200.0}]
    assert not at.exception


def test_edit_button_starts_from_the_estimate_when_nothing_was_changed(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)

    open_editor(at)
    button(at, "Back to estimate").click().run()
    open_editor(at)

    assert phase_name_inputs(at) == ["Design", "Development"]
    assert at.number_input(key="contingency_percent").value == 10.0


def test_a_new_estimation_after_the_editor_starts_from_the_backends_estimate(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    open_editor(at)
    design_id = at.session_state["phases"][0]["id"]
    at.text_input(key=f"phase_name_{design_id}").input("Discovery").run()

    button(at, "Back to sessions").click().run()
    backend.session_id = "99999999-2222-4333-8444-555555555555"
    button(at, "New estimation").click().run()
    submit(at)
    open_editor(at)

    assert phase_name_inputs(at) == ["Design", "Development"]
    assert at.session_state["draft"]["phases"][0]["name"] == "Design"


def test_estimate_page_shows_the_submitted_answers(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(
        at,
        output_format="narrative",
        project_type="internal_tool",
        detail_level="summary",
    )

    markdown = [m.value for m in at.markdown]
    assert any("Project type: Internal tool" in m for m in markdown)
    assert any("Output format: Narrative" in m for m in markdown)
    assert any("Detail level: Summary" in m for m in markdown)
    assert quote_markdown(DESCRIPTION) in markdown
    assert not at.exception


def test_detail_level_is_not_shown_for_other_formats(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at, output_format="line_items", project_type="mobile_app")

    markdown = " ".join(m.value for m in at.markdown)
    assert "Project type: Mobile app" in markdown
    assert "Output format: Line items" in markdown
    assert "Detail level" not in markdown


def test_description_is_shown_as_typed_in_a_quote(backend):
    description = (
        "Clinic portal with *reminders* for 6 sites, see [docs] for $ amounts."
    )
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at, description=description)

    assert any(m.value.startswith("> ") and "reminders" in m.value for m in at.markdown)
    assert not any("<em>" in m.value for m in at.markdown)


def test_session_is_created_when_a_new_estimation_starts_and_kept(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()

    # The home page only lists: an empty session would clutter the list
    assert at.session_state["session_id"] is None
    assert backend.session_calls == 0

    open_form(at)
    assert at.session_state["session_id"] == backend.session_id
    submit(at)

    # Reruns and screen changes do not open another conversation
    assert backend.session_calls == 1
    assert at.session_state["session_id"] == backend.session_id


def test_session_failure_is_shown_and_retried_on_the_next_run(backend):
    backend.session_error = ApiClientError(
        "Could not reach the backend at http://test."
    )
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    assert at.session_state["session_id"] is None
    assert any("Could not start a conversation" in w.value for w in at.warning)
    assert not at.exception

    backend.session_error = None
    at.run()

    assert at.session_state["session_id"] == backend.session_id
    assert not at.warning


def test_form_has_a_pdf_and_word_uploader_for_several_files(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    uploader = at.file_uploader(key="attachments")

    assert uploader.accept_multiple_files
    assert {t.lstrip(".") for t in uploader.allowed_type} == {"pdf", "docx"}


def test_attached_files_are_sent_and_their_names_are_shown(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    at.file_uploader(key="attachments").set_value(
        [
            ("spec.pdf", b"%PDF-data", "application/pdf"),
            ("scope.docx", b"PK-data", "application/octet-stream"),
        ]
    )

    submit(at)

    assert backend.calls[0]["attachments"] == [
        ("spec.pdf", b"%PDF-data", "application/pdf"),
        ("scope.docx", b"PK-data", "application/octet-stream"),
    ]
    assert "Attachments: spec.pdf, scope.docx" in all_text(at)
    assert not at.exception


def test_attachment_error_names_the_file_and_keeps_the_form(backend):
    backend.error = ApiClientError(
        "Request failed (415): notes.pdf: only PDF and Word files", "attachment_error"
    )
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)

    assert [e.value for e in at.error] == [
        "Request failed (415): notes.pdf: only PDF and Word files"
    ]
    assert at.text_area(key="description").value == DESCRIPTION


def test_lost_session_is_reported_and_a_new_one_is_opened_at_once(backend):
    backend.error = ApiClientError(
        "Request failed (404): Session not found.", "session_not_found"
    )
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    backend.session_id = "99999999-2222-4333-8444-555555555555"

    submit(at)

    assert "The conversation was lost" in at.error[0].value
    assert backend.session_calls == 2
    assert at.session_state["session_id"] == backend.session_id

    # The same form can be sent again, now to the new conversation
    backend.error = None
    button(at, "Generate estimate").click().run()

    assert backend.calls[-1]["session_id"] == backend.session_id
    assert not at.error


def test_no_session_blocks_the_send_with_a_message(backend):
    backend.session_error = ApiClientError("Could not reach the backend.")
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)

    assert backend.calls == []
    assert "no conversation" in at.error[0].value


def test_a_followup_continues_the_session_and_a_new_estimation_opens_another(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    first = backend.session_id
    send_followup(at, round_=1)
    assert [c["session_id"] for c in backend.calls] == [first, first]

    backend.session_id = "99999999-2222-4333-8444-555555555555"
    button(at, "Back to sessions").click().run()
    button(at, "New estimation").click().run()
    submit(at, description="A different project: an internal HR tool.")

    assert backend.calls[-1]["session_id"] == backend.session_id != first
    assert backend.session_calls == 2


PROJECT_METADATA = {
    "project_name": "Clinic portal",
    "assumed_team_size": 3,
    "mentioned_technologies": ["React", "Node.js"],
    "agreed_scope": "Booking and reminders",
}


def test_project_metadata_is_shown_as_tags_above_the_estimate(backend):
    backend.reply = make_reply(project_metadata=PROJECT_METADATA)
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)

    text = all_text(at)
    assert r":blue-badge[Project\: Clinic portal]" in " ".join(text)
    assert r":blue-badge[Team\: 3 people]" in " ".join(text)
    assert ":blue-badge[React]" in " ".join(text)
    assert "**Agreed scope:** Booking and reminders" in text
    assert "What we know about the project" in text
    # Above the estimate itself: the markdown elements come in page order
    markdown = [m.value for m in at.markdown]
    tags = next(i for i, v in enumerate(markdown) if ":blue-badge[React]" in v)
    estimate = next(i for i, v in enumerate(markdown) if v.startswith("## Estimate"))
    assert tags < estimate


def test_project_metadata_text_is_escaped(backend):
    backend.reply = make_reply(
        project_metadata={
            "project_name": "[x](http://evil) *b*",
            "mentioned_technologies": [],
        }
    )
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)

    assert any(r"\[x\]\(http\:\/\/evil\)" in t for t in all_text(at))


def test_no_project_metadata_shows_nothing(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)

    submit(at)

    assert "What we know about the project" not in all_text(at)


def test_project_metadata_updates_with_a_followup(backend):
    backend.reply = make_reply(project_metadata=PROJECT_METADATA)
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)

    assert at.session_state["project_metadata"] == PROJECT_METADATA

    backend.reply = make_reply(
        project_metadata={**PROJECT_METADATA, "assumed_team_size": 5}
    )
    send_followup(at, round_=1)

    assert r":blue-badge[Team\: 5 people]" in " ".join(all_text(at))


def labels(at: AppTest) -> list[str]:
    return [b.label for b in at.button]


def test_there_is_no_new_conversation_button(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    assert "New conversation" not in labels(at)

    submit(at)

    assert "New conversation" not in labels(at)
    assert "New estimation" not in labels(at)
    assert "Back to sessions" in labels(at)


def test_the_list_is_empty_until_an_estimate_exists(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    assert "Active sessions" not in [s.value for s in at.subheader]

    open_form(at)
    button(at, "Back").click().run()

    assert "Active sessions" not in [s.value for s in at.subheader]
    assert "Open" not in labels(at)


def open_buttons(at: AppTest) -> list:
    return [b for b in at.button if b.label == "Open"]


def two_sessions(backend, at) -> tuple[str, str]:
    """Two worked on sessions, the second one the latest. Ends on the home page."""
    first, second = backend.session_id, "99999999-2222-4333-8444-555555555555"
    open_form(at)
    submit(at, description="A booking portal for clinics.")
    button(at, "Back to sessions").click().run()
    backend.session_id = second
    button(at, "New estimation").click().run()
    submit(at, description="An internal HR tool.")
    button(at, "Back to sessions").click().run()
    return first, second


def test_the_list_shows_each_session_with_the_latest_first(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()

    two_sessions(backend, at)

    assert "Active sessions" in [s.value for s in at.subheader]
    titles = [m.value for m in at.markdown if m.value.startswith("**")]
    assert titles == [
        "**An internal HR tool\\.**",
        "**A booking portal for clinics\\.**",
    ]
    assert len(open_buttons(at)) == 2


def test_the_list_prefers_the_project_name(backend):
    backend.reply = make_reply(project_metadata=PROJECT_METADATA)
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    button(at, "Back to sessions").click().run()

    assert "**Clinic portal**" in [m.value for m in at.markdown]


def test_a_failing_list_is_reported_and_the_new_estimation_still_works(backend):
    backend.list_error = ApiClientError("Could not reach the backend at http://test.")
    at = AppTest.from_file(str(APP), default_timeout=20).run()

    assert any("Could not load your sessions" in w.value for w in at.warning)
    open_form(at)
    assert len(at.text_area) == 1


def test_opening_a_session_shows_its_estimate_conversation_and_metadata(backend):
    backend.reply = make_reply(project_metadata=PROJECT_METADATA)
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    send_followup(at, round_=1)
    first = backend.session_id
    button(at, "Back to sessions").click().run()
    assert at.session_state["session_id"] is None

    open_buttons(at)[0].click().run()

    assert at.session_state["screen"] == "estimate"
    assert at.session_state["session_id"] == first
    assert at.session_state["turn_number"] == 2
    assert at.session_state["project_metadata"] == PROJECT_METADATA
    assert [m["text"] for m in at.session_state["conversation"]] == [
        DESCRIPTION,
        FOLLOWUP,
    ]
    assert len(at.session_state["llm_history"]) == 2
    assert r":blue-badge[Team\: 3 people]" in " ".join(all_text(at))
    assert not at.exception


def test_a_reopened_session_takes_the_next_turn(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    first, _ = two_sessions(backend, at)

    # The older session is the second row
    open_buttons(at)[1].click().run()
    send_followup(at, round_=0)

    assert backend.calls[-1]["session_id"] == first
    assert at.session_state["turn_number"] == 2


def test_the_sessions_do_not_mix(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    two_sessions(backend, at)

    open_buttons(at)[0].click().run()
    assert [m["text"] for m in at.session_state["conversation"]] == [
        "An internal HR tool."
    ]
    button(at, "Back to sessions").click().run()
    open_buttons(at)[1].click().run()

    assert [m["text"] for m in at.session_state["conversation"]] == [
        "A booking portal for clinics."
    ]


def test_the_editor_edits_are_kept_when_the_session_is_reopened(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    open_editor(at)
    design_id = at.session_state["phases"][0]["id"]
    at.text_input(key=f"phase_name_{design_id}").input("Discovery").run()

    # Straight from the editor: the last edit is saved too
    button(at, "Back to sessions").click().run()
    open_buttons(at)[0].click().run()
    open_editor(at)

    assert phase_name_inputs(at) == ["Discovery", "Development"]


def test_a_gone_session_is_reported_on_the_home_page(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    button(at, "Back to sessions").click().run()
    backend.get_error = ApiClientError("gone", "session_not_found")

    open_buttons(at)[0].click().run()

    assert at.session_state["screen"] == "home"
    assert any("That session is gone" in w.value for w in at.warning)
    assert not at.exception


def test_a_session_lost_while_on_its_estimate_goes_back_to_the_list(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    backend.error = ApiClientError("Request failed (404)", "session_not_found")

    send_followup(at, round_=1)

    assert at.session_state["screen"] == "home"
    assert at.session_state["session_id"] is None
    assert any("The conversation was lost" in w.value for w in at.warning)
    assert not at.exception


def test_back_from_the_form_keeps_what_was_typed(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    at.text_area(key="description").input("A draft I did not send").run()

    button(at, "Back").click().run()
    assert at.session_state["screen"] == "home"
    assert backend.calls == []


FOLLOWUP = "The clinics also need online payments with Stripe."


def send_followup(at: AppTest, text: str = FOLLOWUP, round_: int = 0) -> None:
    at.text_area(key=f"followup_text_{round_}").input(text)
    button(at, "Update estimate").click().run()


def test_estimate_page_offers_to_add_information(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)

    assert at.text_area(key="followup_text_1").value == ""
    assert at.file_uploader(key="followup_files_1") is not None
    assert "Update estimate" in [b.label for b in at.button]


def test_followup_continues_the_conversation_with_the_same_choices(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at, output_format="line_items", project_type="mobile_app")

    send_followup(at, round_=1)

    assert len(backend.calls) == 2
    assert backend.calls[1]["session_id"] == backend.session_id
    assert backend.calls[1]["transcript"] == FOLLOWUP
    assert backend.calls[1]["project_type"] == "mobile_app"
    assert backend.calls[1]["output_format"] == "line_items"
    assert backend.session_calls == 1
    assert not at.exception


def test_followup_shows_the_new_estimate_and_empties_the_form(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    backend.reply = make_reply(estimation="## Second\n\nNow **200 hours**.\n")

    send_followup(at, round_=1)

    assert any("Now **200 hours**" in text for text in all_text(at))
    assert at.text_area(key="followup_text_2").value == ""
    assert at.session_state.screen == "estimate"


def test_followup_files_are_sent(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    at.file_uploader(key="followup_files_1").set_value(
        [("spec.pdf", b"%PDF-data", "application/pdf")]
    )

    send_followup(at, round_=1)

    assert backend.calls[1]["attachments"] == [
        ("spec.pdf", b"%PDF-data", "application/pdf")
    ]


def test_empty_followup_is_not_sent(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)

    send_followup(at, text="", round_=1)

    assert len(backend.calls) == 1
    assert [e.value for e in at.error] == ["Write a message, attach a file, or both."]


def test_short_followup_is_sent(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)

    send_followup(at, text="Add SSO", round_=1)

    assert backend.calls[1]["transcript"] == "Add SSO"


def test_followup_with_only_a_file_is_sent(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    at.file_uploader(key="followup_files_1").set_value(
        [("spec.pdf", b"%PDF-data", "application/pdf")]
    )

    send_followup(at, text="", round_=1)

    assert backend.calls[1]["transcript"] == ""
    assert len(backend.calls[1]["attachments"]) == 1


def test_every_message_of_the_conversation_is_shown_in_order(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    at.file_uploader(key="followup_files_1").set_value(
        [("spec.pdf", b"%PDF-data", "application/pdf")]
    )
    send_followup(at, round_=1)
    send_followup(at, text="And a mobile app too.", round_=2)

    text = all_text(at)
    assert text.index("Message 1") < text.index("Message 2") < text.index("Message 3")
    assert quote_markdown(DESCRIPTION) in text
    assert quote_markdown(FOLLOWUP) in text
    assert quote_markdown("And a mobile app too.") in text
    assert "Attachments: spec.pdf" in text


def test_the_conversation_grows_with_followups_and_a_new_estimation_starts_empty(
    backend,
):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    send_followup(at, round_=1)
    assert at.session_state.conversation[0]["text"] == DESCRIPTION
    assert len(at.session_state.conversation) == 2

    button(at, "Back to sessions").click().run()
    button(at, "New estimation").click().run()
    assert at.session_state.conversation == []


def test_a_vague_turn_is_not_added_to_the_history(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    backend.reply = make_reply(
        status="out_of_scope", estimation="More detail.", estimation_output_data=None
    )

    send_followup(at, round_=1)

    assert len(at.session_state.conversation) == 1


def test_followup_error_keeps_the_estimate_and_the_text(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    backend.error = ApiClientError("Request failed (503): unavailable", "unavailable")

    send_followup(at, round_=1)

    assert [e.value for e in at.error] == ["Request failed (503): unavailable"]
    assert at.text_area(key="followup_text_1").value == FOLLOWUP
    assert at.session_state.screen == "estimate"


def test_vague_followup_keeps_the_estimate_and_shows_the_notice(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    backend.reply = make_reply(
        status="out_of_scope",
        estimation="Please add more detail.",
        estimation_output_data=None,
    )

    send_followup(at, round_=1)

    assert [w.value for w in at.warning] == ["Please add more detail."]
    assert at.text_area(key="followup_text_1").value == FOLLOWUP
    assert at.session_state.screen == "estimate"


def test_a_new_estimation_has_an_empty_followup_form(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)
    at.text_area(key="followup_text_1").input(FOLLOWUP).run()

    button(at, "Back to sessions").click().run()
    button(at, "New estimation").click().run()
    submit(at)

    assert at.text_area(key="followup_text_1").value == ""


def test_the_editor_keeps_showing_the_conversation_without_the_followup_form(backend):
    at = AppTest.from_file(str(APP), default_timeout=20).run()
    open_form(at)
    submit(at)

    open_editor(at)

    assert at.session_state.screen == "edit"
    assert quote_markdown(DESCRIPTION) in all_text(at)
    assert "Back to estimate" in [b.label for b in at.button]
    assert "Update estimate" not in [b.label for b in at.button]
    assert not at.exception
