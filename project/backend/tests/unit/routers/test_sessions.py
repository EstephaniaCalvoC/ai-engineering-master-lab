import uuid

import pytest
from fastapi.testclient import TestClient

from app.services.sessions import get_session_store


@pytest.fixture
def client(main_llm, auth_headers):
    from app.main import app

    get_session_store.cache_clear()
    yield TestClient(app, headers=auth_headers)
    get_session_store.cache_clear()


def test_create_session_returns_a_uuid4(client):
    response = client.post("/api/v1/sessions")

    assert response.status_code == 201
    assert uuid.UUID(response.json()["session_id"]).version == 4


def test_each_call_creates_a_new_session(client):
    first = client.post("/api/v1/sessions").json()["session_id"]
    second = client.post("/api/v1/sessions").json()["session_id"]

    assert first != second
    store = get_session_store()
    assert store.get(first) is not None
    assert store.get(second) is not None


def test_session_uses_the_max_turns_setting(client, monkeypatch):
    monkeypatch.setenv("MAX_TURNS", "3")
    from app.config import get_service_settings

    get_service_settings.cache_clear()
    get_session_store.cache_clear()

    session_id = client.post("/api/v1/sessions").json()["session_id"]

    assert get_session_store().get(session_id).history.max_turns == 3
