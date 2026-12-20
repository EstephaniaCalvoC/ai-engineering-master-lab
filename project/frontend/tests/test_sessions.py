"""The list of sessions and the data to open one again."""

from sessions import history_from_detail, session_caption, session_title


def test_title_prefers_the_project_name_then_the_first_message():
    assert session_title({"project_name": "Clinic portal", "first_message": "x"}) == (
        "Clinic portal"
    )
    assert session_title({"project_name": None, "first_message": " A portal "}) == (
        "A portal"
    )
    assert session_title({"project_name": "", "first_message": ""}) == (
        "Untitled estimate"
    )


def test_caption_counts_the_messages_and_gives_the_date():
    one = session_caption({"turn_number": 1, "updated_at": "2026-12-20T10:05:00+00:00"})
    two = session_caption({"turn_number": 2, "updated_at": "2026-12-20T10:05:00+00:00"})

    assert one.startswith("1 message · updated 2026-12-")
    assert two.startswith("2 messages · updated 2026-12-")


def test_caption_survives_a_missing_or_bad_date():
    assert session_caption({"turn_number": 3}) == "3 messages"
    assert session_caption({"turn_number": 3, "updated_at": "later"}) == "3 messages"


def test_history_has_one_entry_for_each_saved_reply():
    reply = {"source": "llm", "model": "m", "provider": "p", "llm_calls": [{}]}

    entries = history_from_detail({"estimates": [reply, reply]})

    assert len(entries) == 2
    assert entries[0]["step"] == "estimation"
