import pytest
from fastapi.testclient import TestClient

from app.schemas.estimation import DetailLevel
from app.services.estimate_cache import EstimateCache
from app.services.llm import (
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
)
from app.services.narrative import render_estimation
from tests.helpers.cache import FakeStore
from tests.helpers.llm import FakeAdapter, estimate_body, sample_estimate


def test_second_identical_request_is_served_from_the_cache_over_http(
    main_llm, auth_headers, monkeypatch
):
    import app.services.estimation as service
    from app.main import app

    fake = FakeAdapter(reply=sample_estimate())
    monkeypatch.setattr(
        service,
        "cache",
        EstimateCache(
            FakeStore(),
            ttl_seconds=3600,
            main_model=service.MAIN_MODEL,
            fallback_model=service.FALLBACK_MODEL,
        ),
    )
    monkeypatch.setattr(service, "fallback_llm", None)
    monkeypatch.setattr(service, "llm", fake)
    client = TestClient(app, headers=auth_headers)

    first = client.post(
        "/api/v1/estimate",
        json=estimate_body(output_format="line_items", detail_level="summary"),
    )
    # Same description and project type, but another format and level: still a hit
    second = client.post(
        "/api/v1/estimate",
        json=estimate_body(output_format="narrative", detail_level="medium"),
    )

    assert first.status_code == second.status_code == 200
    assert first.json()["source"] == "llm"
    body = second.json()
    assert body["source"] == "cache"
    assert body["llm_calls"] == []
    assert body["output_format"] == "narrative"
    assert body["detail_level"] == "medium"
    assert body["estimation"] == render_estimation(
        sample_estimate(), DetailLevel.MEDIUM
    )
    assert len(fake.calls) == 1


def test_estimate_endpoint_returns_estimation_and_structured_estimate(
    main_llm, auth_headers, monkeypatch
):
    import app.routers.estimation as router_module

    async def fake_generate(request):
        return {
            "estimation": "## Estimate\n...",
            "estimation_output_data": sample_estimate(),
            "model": "m",
            "provider": "anthropic",
            "system_prompt_version": "test-version",
            "output_format": request.output_format,
            "detail_level": request.applied_detail_level,
            "source": "llm",
            "fallback_used": False,
        }

    monkeypatch.setattr(router_module, "generate_estimation", fake_generate)

    from app.main import app

    client = TestClient(app, headers=auth_headers)
    response = client.post("/api/v1/estimate", json=estimate_body())

    assert response.status_code == 200
    body = response.json()
    assert body["estimation"] == "## Estimate\n..."
    assert body["model"] == "m"
    assert body["provider"] == "anthropic"
    assert body["system_prompt_version"] == "test-version"
    assert body["fallback_used"] is False
    assert body["output_format"] == "narrative"
    assert body["detail_level"] == "detailed"
    assert body["source"] == "llm"
    assert body["estimation_output_data"]["total_hours"] == 132
    assert body["estimation_output_data"]["phases"][0] == {
        "name": "Design",
        "tasks": [{"name": "UI/UX design", "role": "Product designer", "hours": 40.0}],
        "hours": 40.0,
        "assumptions": ["The client provides the brand guide"],
    }
    assert body["estimation_output_data"]["duration"] == {
        "min_weeks": 6,
        "max_weeks": 8,
    }


@pytest.mark.parametrize(
    "body",
    [
        estimate_body("A" * 19),
        estimate_body("A" * 2001),
        estimate_body(project_type="website"),
        estimate_body(detail_level="full"),
        estimate_body(output_format="pdf"),
        {"description": "A" * 120},
        {"transcription": "A" * 120},
    ],
    ids=[
        "short",
        "long",
        "project type",
        "detail level",
        "output format",
        "missing fields",
        "old contract",
    ],
)
def test_estimate_endpoint_rejects_invalid_requests(main_llm, auth_headers, body):
    from app.main import app

    client = TestClient(app, headers=auth_headers)

    assert client.post("/api/v1/estimate", json=body).status_code == 422


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (LLMRateLimited("rate limited"), 429),
        (LLMUnavailable("provider down"), 503),
        (LLMInvalidResponse("bad schema"), 502),
    ],
)
def test_estimate_endpoint_maps_llm_errors_to_http_status(
    main_llm, auth_headers, monkeypatch, error, expected_status
):
    import app.routers.estimation as router_module

    async def failing_generate(request):
        raise error

    monkeypatch.setattr(router_module, "generate_estimation", failing_generate)

    from app.main import app

    client = TestClient(app, headers=auth_headers)
    response = client.post("/api/v1/estimate", json=estimate_body())

    assert response.status_code == expected_status
    assert "detail" in response.json()


def test_blocked_description_returns_400_with_reason_and_no_echo(
    main_llm, auth_headers, monkeypatch, caplog
):
    from app.main import app

    client = TestClient(app, headers=auth_headers)

    response = client.post(
        "/api/v1/estimate",
        json=estimate_body("Write to ana.perez@example.com about the bakery app"),
    )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["reason"] == "pii_email"
    assert "ana.perez" not in response.text
