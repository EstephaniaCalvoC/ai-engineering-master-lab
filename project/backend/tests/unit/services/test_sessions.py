import uuid

import pytest

from app.services.sessions import (
    ConversationHistory,
    ProjectMetadata,
    SessionStore,
)


def fill(history: ConversationHistory, turns: int) -> None:
    for i in range(1, turns + 1):
        history.add_turn(f"user {i}", f"assistant {i}")


def test_history_keeps_everything_under_the_limit():
    history = ConversationHistory(max_turns=3)
    fill(history, 2)
    assert history.turn_count == 2
    assert len(history.messages) == 4


def test_history_drops_the_oldest_turns_over_the_limit():
    history = ConversationHistory(max_turns=3)
    fill(history, 5)
    assert history.turn_count == 3
    assert [m["content"] for m in history.messages] == [
        "user 3",
        "assistant 3",
        "user 4",
        "assistant 4",
        "user 5",
        "assistant 5",
    ]


def test_window_always_starts_with_a_user_message():
    history = ConversationHistory(max_turns=2)
    fill(history, 7)
    assert history.messages[0]["role"] == "user"


def test_system_prompt_is_first_and_never_stored():
    history = ConversationHistory(max_turns=1)
    fill(history, 4)
    messages = history.to_messages_list("SYSTEM", "next question")
    assert messages[0] == {"role": "system", "content": "SYSTEM"}
    assert messages[-1] == {"role": "user", "content": "next question"}
    assert len(messages) == 1 + 2 + 1
    assert all(m["role"] != "system" for m in history.messages)


def test_system_prompt_changes_between_calls():
    history = ConversationHistory()
    assert history.to_messages_list("A", "q")[0]["content"] == "A"
    assert history.to_messages_list("B", "q")[0]["content"] == "B"


def test_messages_property_is_a_copy():
    history = ConversationHistory()
    history.add_turn("u", "a")
    history.messages.clear()
    assert history.turn_count == 1


def test_max_turns_must_be_positive():
    with pytest.raises(ValueError):
        ConversationHistory(max_turns=0)


def test_metadata_starts_empty():
    metadata = ProjectMetadata()
    assert metadata.is_empty()
    assert metadata.mentioned_technologies == []


def test_metadata_with_a_value_is_not_empty():
    assert not ProjectMetadata(project_name="Apollo").is_empty()


def test_metadata_rejects_a_team_size_below_one():
    with pytest.raises(ValueError):
        ProjectMetadata(assumed_team_size=0)


def test_store_creates_sessions_with_uuid4_ids():
    store = SessionStore()
    session = store.create()
    assert uuid.UUID(session.session_id).version == 4
    assert store.get(session.session_id) is session


def test_store_returns_none_for_an_unknown_id():
    assert SessionStore().get("nope") is None


def test_sessions_do_not_share_state():
    store = SessionStore(max_turns=2)
    first, second = store.create(), store.create()
    first.history.add_turn("u", "a")
    first.metadata.project_name = "Apollo"
    assert second.history.turn_count == 0
    assert second.metadata.is_empty()
    assert first.session_id != second.session_id


def test_store_passes_max_turns_to_each_history():
    session = SessionStore(max_turns=2).create()
    fill(session.history, 5)
    assert session.history.turn_count == 2
