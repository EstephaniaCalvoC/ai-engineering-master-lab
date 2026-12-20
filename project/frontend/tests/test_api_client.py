import json

import httpx
import pytest

from api_client import (
    ApiClientError,
    create_estimate,
    create_session,
    create_session_estimate,
    get_session,
    list_sessions,
)

API_KEY = "test-backend-key-" + "x" * 32
REQUEST = {
    "description": "A" * 120,
    "project_type": "web_saas",
    "detail_level": "detailed",
    "output_format": "narrative",
}
ESTIMATE = {
    "estimation": "## Estimate",
    "estimation_output_data": {
        "phases": [],
        "team": [],
        "duration": {},
        "contingency": {},
    },
    "source": "llm",
}


def call_estimate(handle, **overrides) -> dict:
    return create_estimate(
        "http://test",
        **{**REQUEST, **overrides},
        transport=httpx.MockTransport(handle),
        api_key=API_KEY,
    )


def test_create_estimate_sends_the_request_fields_and_key():
    sent = []

    def handle(request):
        sent.append(
            (
                request.url.path,
                request.headers["X-API-Key"],
                json.loads(request.content),
            )
        )
        return httpx.Response(200, json=ESTIMATE)

    assert call_estimate(handle) == ESTIMATE
    assert sent == [("/api/v1/estimate", API_KEY, REQUEST)]


@pytest.mark.parametrize("source", ["llm", "cache"])
def test_create_estimate_accepts_both_sources(source):
    result = call_estimate(
        lambda request: httpx.Response(200, json={**ESTIMATE, "source": source})
    )

    assert result["source"] == source


def test_validation_error_carries_the_error_code():
    detail = [{"type": "string_too_short", "msg": "too short"}]

    with pytest.raises(ApiClientError, match=r"422\): too short") as caught:
        call_estimate(lambda request: httpx.Response(422, json={"detail": detail}))

    assert caught.value.code == "string_too_short"


def test_blocked_input_shows_its_message_and_carries_the_reason():
    detail = {"reason": "pii_email", "message": "Remove the email."}

    with pytest.raises(ApiClientError, match=r"400\): Remove the email") as caught:
        call_estimate(lambda request: httpx.Response(400, json={"detail": detail}))

    assert caught.value.code == "pii_email"


@pytest.mark.parametrize(
    ("status_code", "body", "message"),
    [
        (401, {"detail": API_KEY}, "BACKEND_API_KEY"),
        (422, {"detail": [{"msg": "too long"}]}, r"422\): too long"),
        (429, {"detail": "Try later."}, r"429\): Try later"),
        (503, {"detail": "Unavailable."}, r"503\): Unavailable"),
    ],
)
def test_create_estimate_error_status_is_readable(status_code, body, message):
    with pytest.raises(ApiClientError, match=message) as caught:
        call_estimate(lambda request: httpx.Response(status_code, json=body))

    assert API_KEY not in str(caught.value)


def without(key: str) -> str:
    return json.dumps({k: v for k, v in ESTIMATE.items() if k != key})


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        "{}",
        without("source"),
        json.dumps({**ESTIMATE, "source": "fallback"}),
        json.dumps({**ESTIMATE, "estimation": None}),
        json.dumps({**ESTIMATE, "estimation_output_data": None}),
        json.dumps(
            {
                **ESTIMATE,
                "estimation_output_data": {"phases": [], "team": [], "duration": {}},
            }
        ),
    ],
    ids=[
        "not json",
        "list",
        "empty object",
        "no source",
        "unknown source",
        "no text",
        "no data",
        "old format without contingency",
    ],
)
def test_create_estimate_invalid_reply_raises(body):
    with pytest.raises(ApiClientError, match="invalid reply"):
        call_estimate(lambda request: httpx.Response(200, text=body))


@pytest.mark.parametrize(
    ("error", "message"),
    [(httpx.ReadTimeout, "too long"), (httpx.ConnectError, "Could not reach")],
)
def test_create_estimate_network_failure_raises(error, message):
    def fail(request):
        raise error("failed", request=request)

    with pytest.raises(ApiClientError, match=message):
        call_estimate(fail)


def test_create_estimate_accepts_an_out_of_scope_reply_without_data():
    body = {
        "status": "out_of_scope",
        "estimation": "## Out of scope",
        "estimation_output_data": None,
        "source": "llm",
    }

    result = call_estimate(lambda request: httpx.Response(200, json=body))

    assert result["status"] == "out_of_scope"


def test_create_estimate_rejects_an_estimated_reply_without_data():
    body = {**ESTIMATE, "status": "estimated", "estimation_output_data": None}

    with pytest.raises(ApiClientError, match="invalid reply"):
        call_estimate(lambda request: httpx.Response(200, json=body))


# --- Sessions (S5-010-F) ---

SESSION_ID = "11111111-2222-4333-8444-555555555555"
SESSION_ESTIMATE = {**ESTIMATE, "project_metadata": {}, "turn_number": 1}


def call_session_estimate(handle, **overrides) -> dict:
    fields = {
        "session_id": SESSION_ID,
        "transcript": REQUEST["description"],
        "project_type": "web_saas",
        "detail_level": "detailed",
        "output_format": "narrative",
        **overrides,
    }
    return create_session_estimate(
        "http://test",
        **fields,
        transport=httpx.MockTransport(handle),
        api_key=API_KEY,
    )


def test_create_session_posts_with_the_key_and_returns_the_id():
    sent = []

    def handle(request):
        sent.append((request.method, request.url.path, request.headers["X-API-Key"]))
        return httpx.Response(201, json={"session_id": SESSION_ID})

    session_id = create_session(
        "http://test", api_key=API_KEY, transport=httpx.MockTransport(handle)
    )

    assert session_id == SESSION_ID
    assert sent == [("POST", "/api/v1/sessions", API_KEY)]


@pytest.mark.parametrize("body", [{}, {"session_id": ""}, {"session_id": 7}, []])
def test_create_session_invalid_reply_raises(body):
    with pytest.raises(ApiClientError, match="invalid reply"):
        create_session(
            "http://test",
            api_key=API_KEY,
            transport=httpx.MockTransport(lambda r: httpx.Response(201, json=body)),
        )


def test_create_session_wrong_key_raises_the_key_message():
    with pytest.raises(ApiClientError, match="BACKEND_API_KEY"):
        create_session(
            "http://test",
            api_key=API_KEY,
            transport=httpx.MockTransport(lambda r: httpx.Response(401, json={})),
        )


def test_session_estimate_sends_multipart_with_fields_and_files():
    sent = []

    def handle(request):
        sent.append(
            (request.url.path, request.headers["content-type"], request.content)
        )
        return httpx.Response(200, json=SESSION_ESTIMATE)

    result = call_session_estimate(
        handle, attachments=[("spec.pdf", b"%PDF-data", "application/pdf")]
    )

    assert result == SESSION_ESTIMATE
    path, content_type, body = sent[0]
    assert path == f"/api/v1/sessions/{SESSION_ID}/estimate"
    assert content_type.startswith("multipart/form-data")
    assert b'name="transcript"' in body
    assert REQUEST["description"].encode() in body
    assert b'name="output_format"' in body
    assert b'name="attachments"; filename="spec.pdf"' in body
    assert b"%PDF-data" in body


def test_session_estimate_without_files_sends_the_fields_as_a_form():
    # httpx sends a plain form when there is no file. The backend reads both the same way
    # (its router tests post without files too).
    sent = []

    def handle(request):
        sent.append((request.headers["content-type"], request.content))
        return httpx.Response(200, json=SESSION_ESTIMATE)

    call_session_estimate(handle)

    content_type, body = sent[0]
    assert content_type == "application/x-www-form-urlencoded"
    assert b"transcript=" in body
    assert b"attachments" not in body


@pytest.mark.parametrize(
    "body",
    [
        ESTIMATE,
        {**SESSION_ESTIMATE, "turn_number": "1"},
        {**SESSION_ESTIMATE, "project_metadata": []},
    ],
    ids=["no session fields", "turn is not a number", "metadata is not an object"],
)
def test_session_estimate_invalid_reply_raises(body):
    with pytest.raises(ApiClientError, match="invalid reply"):
        call_session_estimate(lambda request: httpx.Response(200, json=body))


@pytest.mark.parametrize(
    ("status_code", "detail", "message", "code"),
    [
        (404, "Session not found.", r"404\): Session not found", "session_not_found"),
        (
            415,
            {"filename": "notes.txt", "message": "only PDF and Word files"},
            r"415\): notes.txt: only PDF and Word files",
            "attachment_error",
        ),
        (
            413,
            {"filename": "big.pdf", "message": "the file is too large"},
            r"413\): big.pdf: the file is too large",
            "attachment_error",
        ),
    ],
)
def test_session_estimate_errors_are_readable_and_coded(
    status_code, detail, message, code
):
    with pytest.raises(ApiClientError, match=message) as caught:
        call_session_estimate(
            lambda request: httpx.Response(status_code, json={"detail": detail})
        )

    assert caught.value.code == code


# --- Going back to a session ---

ROW = {
    "session_id": SESSION_ID,
    "project_name": None,
    "first_message": "A booking portal",
    "turn_number": 1,
    "created_at": "2026-12-20T10:00:00Z",
    "updated_at": "2026-12-20T10:05:00Z",
}
DETAIL = {
    "session_id": SESSION_ID,
    "project_metadata": {},
    "turn_number": 1,
    "conversation": [{"text": "A booking portal", "attachments": []}],
    "options": {
        "project_type": "web_saas",
        "detail_level": "detailed",
        "output_format": "narrative",
    },
    "estimates": [SESSION_ESTIMATE],
}


def test_list_sessions_gets_the_rows_with_the_key():
    sent = []

    def handle(request):
        sent.append((request.method, request.url.path, request.headers["X-API-Key"]))
        return httpx.Response(200, json={"sessions": [ROW]})

    rows = list_sessions(
        "http://test", api_key=API_KEY, transport=httpx.MockTransport(handle)
    )

    assert rows == [ROW]
    assert sent == [("GET", "/api/v1/sessions", API_KEY)]


@pytest.mark.parametrize(
    "body",
    [{}, [], {"sessions": "x"}, {"sessions": [{"session_id": "a"}]}, {"sessions": [1]}],
)
def test_list_sessions_invalid_reply_raises(body):
    with pytest.raises(ApiClientError, match="invalid reply"):
        list_sessions(
            "http://test",
            api_key=API_KEY,
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)),
        )


def test_get_session_gets_the_detail_by_id():
    sent = []

    def handle(request):
        sent.append((request.method, request.url.path))
        return httpx.Response(200, json=DETAIL)

    detail = get_session(
        "http://test",
        session_id=SESSION_ID,
        api_key=API_KEY,
        transport=httpx.MockTransport(handle),
    )

    assert detail == DETAIL
    assert sent == [("GET", f"/api/v1/sessions/{SESSION_ID}")]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {**DETAIL, "estimates": []},
        {**DETAIL, "conversation": []},
        {**DETAIL, "estimates": [SESSION_ESTIMATE, SESSION_ESTIMATE]},
        {**DETAIL, "options": None},
        {**DETAIL, "estimates": [{**SESSION_ESTIMATE, "estimation_output_data": None}]},
    ],
)
def test_get_session_invalid_reply_raises(body):
    with pytest.raises(ApiClientError, match="invalid reply"):
        get_session(
            "http://test",
            session_id=SESSION_ID,
            api_key=API_KEY,
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)),
        )


def test_get_session_unknown_id_carries_the_not_found_code():
    with pytest.raises(ApiClientError) as caught:
        get_session(
            "http://test",
            session_id=SESSION_ID,
            api_key=API_KEY,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(404, json={"detail": "Session not found."})
            ),
        )

    assert caught.value.code == "session_not_found"
