import logging
import uuid

import pytest
from fastapi.testclient import TestClient

from app.services.llm import LLMInvalidResponse
from tests.helpers.llm import FakeAdapter, sample_estimate
from tests.helpers.logs import events_named

TRANSCRIPTION = "SECRET-TRANSCRIPTION " * 10


@pytest.fixture
def client(main_llm, auth_headers, monkeypatch):
    from app.main import app

    return TestClient(app, headers=auth_headers)


@pytest.fixture
def fake_llm(client, monkeypatch):
    """A fake provider behind the real logging wrapper."""
    import app.services.estimation as service
    from app.services.llm.logged_adapter import LoggedAdapter

    def use(**kwargs):
        inner = FakeAdapter(**kwargs)
        wrapped = LoggedAdapter(inner, prices=service.prices, fallback_used=False)
        monkeypatch.setattr(service, "llm", wrapped)
        monkeypatch.setattr(service, "fallback_llm", None)
        return inner

    return use


def test_a_request_without_an_id_gets_one(client):
    response = client.get("/health")

    assert uuid.UUID(response.headers["X-Request-ID"]).version == 4


@pytest.mark.parametrize(
    "request_id",
    [
        "3f2b8c1e-9a4d-4e7b-8c21-5d6f0a1b2c3d",
        "3F2B8C1E-9A4D-4E7B-8C21-5D6F0A1B2C3D",
    ],
)
def test_a_valid_id_is_used(client, request_id):
    response = client.get("/health", headers={"X-Request-ID": request_id})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == request_id


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "abc",
        "3f2b8c1e9a4d4e7b8c215d6f0a1b2c3d",
        "{3f2b8c1e-9a4d-4e7b-8c21-5d6f0a1b2c3d}",
        "urn:uuid:3f2b8c1e-9a4d-4e7b-8c21-5d6f0a1b2c3d",
        "3f2b8c1e-9a4d-4e7b-8c21-5d6f0a1b2c3d ",
        "zf2b8c1e-9a4d-4e7b-8c21-5d6f0a1b2c3d",
    ],
)
def test_an_invalid_id_gets_400_without_calling_the_llm(
    client, fake_llm, caplog, bad_id
):
    inner = fake_llm(reply=sample_estimate())

    with caplog.at_level(logging.INFO):
        response = client.post(
            "/api/v1/estimate",
            json={"transcription": TRANSCRIPTION},
            headers={"X-Request-ID": bad_id},
        )

    assert response.status_code == 400
    assert response.json()["detail"][0]["type"] == "invalid_request_id"
    new_id = response.headers["X-Request-ID"]
    assert new_id != bad_id
    uuid.UUID(new_id)
    assert inner.calls == []
    [event] = events_named(caplog, "request_completed")
    assert (event["status"], event["request_id"]) == (400, new_id)
    if bad_id:
        assert bad_id not in str(event)


def test_two_ids_are_rejected(client):
    value = "3f2b8c1e-9a4d-4e7b-8c21-5d6f0a1b2c3d"

    response = client.get(
        "/health", headers=[("X-Request-ID", value), ("X-Request-ID", value)]
    )

    assert response.status_code == 400


def test_estimate_logs_share_the_request_id(client, fake_llm, caplog):
    fake_llm(reply=sample_estimate())

    with caplog.at_level(logging.INFO):
        response = client.post(
            "/api/v1/estimate", json={"transcription": TRANSCRIPTION}
        )

    request_id = response.headers["X-Request-ID"]
    [call] = events_named(caplog, "llm_call_completed")
    [done] = events_named(caplog, "request_completed")
    assert call["request_id"] == done["request_id"] == request_id
    assert call["operation"] == "estimate"
    assert call["prompt_version"]
    assert (done["method"], done["path"], done["status"]) == (
        "POST",
        "/api/v1/estimate",
        200,
    )
    assert "SECRET" not in caplog.text


def test_each_request_has_its_own_id(client, caplog):
    with caplog.at_level(logging.DEBUG):
        first = client.get("/health").headers["X-Request-ID"]
        second = client.get("/health").headers["X-Request-ID"]

    assert first != second
    events = events_named(caplog, "request_completed")
    assert [event["request_id"] for event in events] == [first, second]
    # Health checks are frequent, so they are logged at DEBUG only
    assert {event["level"] for event in events} == {"debug"}


@pytest.mark.parametrize(
    "chunks, outcome",
    [
        (("STATUS: questions\n", "SECRET-REPLY"), "llm_call_completed"),
        # The service rejects the reply and stops reading it
        (("SECRET-REPLY without a status line", "more"), "llm_call_cancelled"),
    ],
)
def test_chat_stream_logs_the_call_with_the_request_id(
    client, fake_llm, caplog, chunks, outcome
):
    fake_llm(stream_chunks=chunks)

    with caplog.at_level(logging.INFO):
        response = client.post(
            "/api/v1/estimate/chat", json={"transcription": TRANSCRIPTION}
        )

    request_id = response.headers["X-Request-ID"]
    [call] = events_named(caplog, outcome)
    [done] = events_named(caplog, "request_completed")
    assert call["request_id"] == done["request_id"] == request_id
    assert call["operation"] == "chat"
    assert "SECRET" not in caplog.text


def test_llm_error_logs_leave_out_the_error_message(client, fake_llm, caplog):
    fake_llm(error=LLMInvalidResponse("quotes SECRET-REPLY"))

    with caplog.at_level(logging.INFO):
        response = client.post(
            "/api/v1/estimate", json={"transcription": TRANSCRIPTION}
        )

    assert response.status_code == 502
    [event] = events_named(caplog, "llm_request_failed")
    assert event["error_type"] == "LLMInvalidResponse"
    assert "SECRET" not in caplog.text
