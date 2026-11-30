import json

import httpx
import pytest

from api_client import (
    ChatClientError,
    ChatStream,
    create_estimate,
    parse_sse,
)

API_KEY = "test-backend-key-" + "x" * 32


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def make_stream(status_code: int = 200, **response_kwargs) -> ChatStream:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(status_code, **response_kwargs)
    )
    return ChatStream("http://test", "transcript", transport=transport, api_key=API_KEY)


@pytest.mark.parametrize(
    ("session_id", "body"),
    [
        (None, {"transcription": "hello"}),
        ("s1", {"session_id": "s1", "answer": "hello"}),
    ],
)
def test_stream_sends_only_the_new_message(session_id, body):
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, text=sse("final", {"status": "questions"}))

    transport = httpx.MockTransport(handle)
    list(ChatStream("http://test", "hello", session_id, transport, api_key=API_KEY))

    assert sent == [body]


def test_rejected_round_carries_the_error_code():
    detail = [{"type": "session_not_found", "msg": "Start a new one."}]
    stream = make_stream(404, json={"detail": detail})

    with pytest.raises(ChatClientError, match="Start a new one") as caught:
        list(stream)

    assert caught.value.code == "session_not_found"


def test_parse_sse_skips_comments_and_reads_events():
    lines = [": ping", "", "event: delta", 'data: {"text": "a\\nb"}', ""]

    assert list(parse_sse(lines)) == [("delta", {"text": "a\nb"})]


def test_stream_yields_deltas_and_keeps_final():
    body = (
        sse("delta", {"text": "Hello "})
        + sse("delta", {"text": "world"})
        + sse("final", {"status": "questions", "project_context": None})
    )
    stream = make_stream(text=body)

    assert list(stream) == ["Hello ", "world"]
    assert stream.final == {"status": "questions", "project_context": None}


def test_error_event_raises_after_earlier_deltas():
    body = sse("delta", {"text": "partial"}) + sse(
        "error", {"code": "unavailable", "message": "Provider is down."}
    )
    received = []

    with pytest.raises(ChatClientError, match="Provider is down."):
        received.extend(make_stream(text=body))

    assert received == ["partial"]


def test_validation_error_status_is_readable():
    stream = make_stream(422, json={"detail": [{"msg": "too short"}]})

    with pytest.raises(ChatClientError, match=r"422\): too short"):
        list(stream)


def test_stream_without_final_event_raises():
    stream = make_stream(text=sse("delta", {"text": "half"}))

    with pytest.raises(ChatClientError, match="cut off"):
        list(stream)


def test_invalid_json_raises():
    stream = make_stream(text="event: delta\ndata: not-json\n\n")

    with pytest.raises(ChatClientError, match="invalid reply"):
        list(stream)


def test_connection_failure_raises():
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    stream = ChatStream(
        "http://test",
        "transcript",
        transport=httpx.MockTransport(refuse),
        api_key=API_KEY,
    )

    with pytest.raises(ChatClientError, match="Could not reach"):
        list(stream)


def test_stream_sends_the_api_key_header():
    sent = []

    def handle(request):
        sent.append(request.headers["X-API-Key"])
        return httpx.Response(200, text=sse("final", {"status": "questions"}))

    transport = httpx.MockTransport(handle)
    list(ChatStream("http://test", "hello", transport=transport, api_key=API_KEY))

    assert sent == [API_KEY]


def test_rejected_key_gives_a_clear_message_without_the_key():
    # Even if the reply echoed the key, the message is fixed text
    stream = make_stream(401, json={"detail": [{"type": "x", "msg": API_KEY}]})

    with pytest.raises(ChatClientError, match="BACKEND_API_KEY") as caught:
        list(stream)

    assert caught.value.code == "unauthorized"
    assert API_KEY not in str(caught.value)


ESTIMATE = {
    "estimation": "## Estimate",
    "estimation_output_data": {
        "phases": [],
        "team": [],
        "duration": {},
        "contingency": {},
    },
}


def call_estimate(handle) -> dict:
    return create_estimate(
        "http://test", "context", httpx.MockTransport(handle), api_key=API_KEY
    )


def test_create_estimate_sends_the_context_and_key():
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
    assert sent == [("/api/v1/estimate", API_KEY, {"transcription": "context"})]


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
    with pytest.raises(ChatClientError, match=message) as caught:
        call_estimate(lambda request: httpx.Response(status_code, json=body))

    assert API_KEY not in str(caught.value)


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        "{}",
        '{"estimation": "x", "estimation_output_data": null}',
        '{"estimation": "x", "estimation_output_data": {"phases": []}}',
        # A backend with the old format, without contingency
        (
            '{"estimation": "x", "estimation_output_data": '
            '{"phases": [], "team": [], "duration": {}}}'
        ),
    ],
)
def test_create_estimate_invalid_reply_raises(body):
    with pytest.raises(ChatClientError, match="invalid reply"):
        call_estimate(lambda request: httpx.Response(200, text=body))


@pytest.mark.parametrize(
    ("error", "message"),
    [(httpx.ReadTimeout, "too long"), (httpx.ConnectError, "Could not reach")],
)
def test_create_estimate_network_failure_raises(error, message):
    def fail(request):
        raise error("failed", request=request)

    with pytest.raises(ChatClientError, match=message):
        call_estimate(fail)
