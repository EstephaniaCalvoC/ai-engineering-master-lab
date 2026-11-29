import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import AuthSettings, get_auth_settings

VALID_BODY = {"transcription": "A" * 120}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-API-Key": ""},
        {"X-API-Key": "w" * 40},
        # Non-ASCII bytes must be rejected, not crash the comparison
        {"X-API-Key": ("ñ" * 40).encode("latin-1")},
    ],
    ids=["missing", "empty", "wrong", "non-ascii"],
)
@pytest.mark.parametrize("path", ["/api/v1/estimate", "/api/v1/estimate/chat"])
def test_rejected_request_never_reaches_the_services(
    main_llm, monkeypatch, path, headers
):
    import app.routers.estimation as router_module

    def fail(*args, **kwargs):
        raise AssertionError("an unauthenticated request reached the service layer")

    monkeypatch.setattr(router_module, "generate_estimation", fail)
    monkeypatch.setattr(router_module, "open_turn", fail)
    monkeypatch.setattr(router_module, "stream_refinement_chat", fail)
    from app.main import app

    response = TestClient(app).post(path, json=VALID_BODY, headers=headers)

    assert response.status_code == 401
    assert response.json()["detail"][0]["type"] == "unauthorized"


def test_every_api_v1_route_requires_the_key(main_llm):
    from app.main import app

    # The OpenAPI schema lists the routes of every router, so a future one is covered
    operations = [
        (method, path)
        for path, item in app.openapi()["paths"].items()
        if path.startswith("/api/v1")
        for method in item
    ]
    assert operations
    client = TestClient(app)
    for method, path in operations:
        assert client.request(method, path).status_code == 401, (method, path)


def test_valid_key_is_accepted(main_llm, auth_headers):
    from app.main import app

    # An unknown session gets past authentication and reaches the session lookup
    response = TestClient(app).post(
        "/api/v1/estimate/chat",
        json={"session_id": "nope", "answer": "x"},
        headers=auth_headers,
    )

    assert response.status_code == 404


def test_health_needs_no_key():
    from app.main import app

    assert TestClient(app).get("/health").status_code == 200


def test_startup_fails_without_a_key(main_llm, monkeypatch):
    from app.main import app

    monkeypatch.delenv("BACKEND_API_KEY")
    get_auth_settings.cache_clear()

    # Entering the client runs the lifespan, which loads the settings
    with pytest.raises(ValidationError, match="BACKEND_API_KEY"), TestClient(app):
        pass


@pytest.mark.parametrize(
    "key",
    ["", "short-secret", "has a space " * 4, "ñ" * 40],
    ids=["empty", "short", "space", "non-ascii"],
)
def test_invalid_keys_are_rejected_without_showing_them(monkeypatch, key):
    monkeypatch.setenv("BACKEND_API_KEY", key)

    with pytest.raises(ValidationError) as caught:
        AuthSettings()

    if key:
        assert key not in str(caught.value)
