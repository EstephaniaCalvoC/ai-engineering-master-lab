import json

import httpx
import pytest

from api_client import ApiClientError, create_estimate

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
