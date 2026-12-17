"""The traces of whole requests: real LiteLLM calls and its OpenInference instrumentor, a local fake
provider, and spans kept in memory. Nothing is sent to a provider or to Arize."""

import importlib
import json
import logging

import pytest
from fastapi.testclient import TestClient
from openinference.instrumentation.litellm import LiteLLMInstrumentor
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from app.config import get_service_settings
from app.config.tracing import FULL_CONTENT
from tests.helpers.fake_provider import FakeProvider
from tests.helpers.llm import estimate_body
from tests.helpers.logs import events_named

TRANSCRIPTION = "INPUT-MARKER " * 12
PROVIDER_KEY = "sk-PROVIDER-KEY-MARKER"
MODELS = {"anthropic": "claude-haiku-5-5", "openai": "gpt-6-luna"}
# The instrumentor's span for one HTTP request, with either provider
AUTO_SPAN = "acompletion"


@pytest.fixture(scope="module")
def exporter():
    # OpenTelemetry accepts a global provider only once per process
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    trace.set_tracer_provider(provider)
    instrumentor = LiteLLMInstrumentor()
    instrumentor.instrument(tracer_provider=provider, config=FULL_CONTENT)
    yield memory
    instrumentor.uninstrument()


@pytest.fixture
def provider():
    fake = FakeProvider()
    yield fake
    fake.close()


@pytest.fixture
def start_app(main_llm, auth_headers, monkeypatch, exporter, provider):
    """Build the app with real adapters that call the fake provider."""

    def start(main="anthropic", fallback=None, retries=0, env=None):
        settings = {
            "MAIN_LLM_PROVIDER": main,
            "MAIN_LLM_MODEL": MODELS[main],
            "FALLBACK_LLM_PROVIDER": fallback or "",
            "FALLBACK_LLM_MODEL": MODELS.get(fallback, ""),
            "FALLBACK_PROVIDER_API_KEY": "TEST_FALLBACK_API_KEY" if fallback else "",
            "TEST_MAIN_API_KEY": PROVIDER_KEY,
            "TEST_FALLBACK_API_KEY": PROVIDER_KEY,
            "ANTHROPIC_BASE_URL": provider.url,
            "OPENAI_BASE_URL": f"{provider.url}/v1",
            "LLM_MAX_RETRIES": str(retries),
            **(env or {}),
        }
        for key, value in settings.items():
            monkeypatch.setenv(key, value)
        get_service_settings.cache_clear()

        import app.services.estimation as service

        importlib.reload(service)
        from app.main import app

        exporter.clear()
        return app

    yield start


@pytest.fixture
def start_client(start_app, auth_headers):
    return lambda **kwargs: TestClient(start_app(**kwargs), headers=auth_headers)


def post(client, body=None):
    return client.post("/api/v1/estimate", json=body or estimate_body(TRANSCRIPTION))


def named(spans, name):
    return [span for span in spans if span.name == name]


def one(spans, name):
    [span] = named(spans, name)
    return span


def parent_of(spans, span):
    return next(s for s in spans if s.context.span_id == span.parent.span_id)


def ancestors(spans, span):
    names = []
    while span.parent is not None:
        span = parent_of(spans, span)
        names.append(span.name)
    return names


def everything(span) -> str:
    """All the text a span would export."""
    return json.dumps(
        [
            dict(span.attributes),
            [dict(event.attributes) for event in span.events],
            span.status.description,
        ],
        default=str,
    )


@pytest.mark.parametrize("main", ["anthropic", "openai"])
def test_span_tree_has_default_and_app_spans(start_client, exporter, caplog, main):
    client = start_client(main=main)

    with caplog.at_level(logging.INFO):
        response = post(client)

    assert response.status_code == 200
    spans = exporter.get_finished_spans()
    auto = one(spans, AUTO_SPAN)
    call = one(spans, "llm_call")
    operation = one(spans, "estimate")
    assert parent_of(spans, auto) == call
    assert parent_of(spans, call) == operation
    http = ancestors(spans, operation)[-1]
    assert http.startswith("POST /api/v1/estimate")
    assert parent_of(spans, operation).name == "fastapi.endpoint"
    assert len({span.context.trace_id for span in spans}) == 1

    request_id = response.headers["X-Request-ID"]
    for span in (one(spans, http), operation, call):
        assert span.attributes["request_id"] == request_id
    for span in (operation, call):
        assert span.attributes["openinference.span.kind"] == "CHAIN"
        assert span.attributes["operation"] == "estimate"
        assert span.attributes["prompt_version"]
        assert span.attributes["environment"] == "production"
        assert span.attributes["outcome"] == "completed"
        assert span.status.status_code == StatusCode.OK
        assert not any(key.startswith("llm.") for key in span.attributes)

    # Only the automatic span counts tokens for Arize; its prompt total includes cache
    assert [s for s in spans if "llm.token_count.prompt" in s.attributes] == [auto]
    assert auto.attributes["openinference.span.kind"] == "LLM"
    assert auto.attributes["llm.token_count.prompt"] == 140

    [log] = events_named(caplog, "llm_call_completed")
    attributes = call.attributes
    assert (attributes["provider"], attributes["model"]) == (main, MODELS[main])
    for field in ("tokens_in", "tokens_cache_read", "tokens_cache_write"):
        assert attributes[f"app.{field}"] == log[field]
    assert (attributes["app.tokens_in"], attributes["app.tokens_out"]) == (100, 20)
    assert attributes["app.cost_usd"] == log["cost_usd"] > 0
    assert attributes["latency_ms"] == log["latency_ms"]
    assert attributes["retry_count"] == log["retry_count"] == 0
    assert attributes["fallback_used"] is False
    assert "time_to_first_token_ms" not in attributes
    assert log["time_to_first_token_ms"] is None
    assert operation.attributes["latency_ms"] >= attributes["latency_ms"]


@pytest.mark.parametrize("main", ["anthropic", "openai"])
def test_traces_hold_full_content_and_no_keys_even_with_hide_settings(
    start_client, exporter, monkeypatch, auth_headers, main
):
    for name in ("OPENINFERENCE_HIDE_INPUTS", "OPENINFERENCE_HIDE_OUTPUTS"):
        monkeypatch.setenv(name, "true")
    client = start_client(main=main)

    post(client)

    spans = exporter.get_finished_spans()
    reply = "UI/UX design"
    for name in ("estimate", "llm_call", AUTO_SPAN):
        text = everything(one(spans, name))
        assert "INPUT-MARKER" in text
        assert reply in text
    exported = " ".join(everything(span) for span in spans)
    assert PROVIDER_KEY not in exported
    assert auth_headers["X-API-Key"] not in exported


@pytest.mark.parametrize("main", ["anthropic", "openai"])
def test_retries_and_fallback_have_their_own_calls(
    start_client, exporter, provider, caplog, main
):
    provider.failing = {"anthropic"}
    client = start_client(fallback="openai", retries=2)

    with caplog.at_level(logging.INFO):
        post(client)

    spans = exporter.get_finished_spans()
    failed, succeeded = named(spans, "llm_call")
    parent = one(spans, "estimate")
    assert parent_of(spans, failed) == parent_of(spans, succeeded) == parent
    assert (failed.attributes["outcome"], failed.attributes["retry_count"]) == (
        "failed",
        2,
    )
    assert failed.status.status_code == StatusCode.ERROR
    assert failed.attributes["http_status"] == 500
    assert succeeded.attributes["retry_count"] == 0
    assert succeeded.attributes["fallback_used"] is True
    assert parent.attributes["fallback_used"] is True
    assert parent.status.status_code == StatusCode.OK
    # One provider span per HTTP request: three failed ones, then the fallback's
    parents = [parent_of(spans, span) for span in named(spans, AUTO_SPAN)]
    assert parents == [failed, failed, failed, succeeded]
    [log] = events_named(caplog, "llm_call_failed")
    assert log["retry_count"] == 2


@pytest.mark.parametrize("main", ["anthropic", "openai"])
def test_a_retry_that_succeeds_is_counted(start_client, exporter, provider, main):
    provider.fail_next = 1
    client = start_client(main=main, retries=2)

    post(client)

    spans = exporter.get_finished_spans()
    call = one(spans, "llm_call")
    assert call.attributes["retry_count"] == 1
    attempts = named(spans, AUTO_SPAN)
    assert [parent_of(spans, span) for span in attempts] == [call, call]
    assert [span.status.status_code for span in attempts] == [
        StatusCode.ERROR,
        StatusCode.OK,
    ]


def test_invalid_estimate_is_failed_with_the_error_in_the_trace(
    start_client, exporter, provider
):
    provider.estimate_reply = "REPLY-MARKER is not JSON"
    client = start_client()

    assert post(client).status_code == 502

    from app.services.estimation import MAX_RE_PROMPTS

    spans = exporter.get_finished_spans()
    span = one(spans, "estimate")
    assert span.status.status_code == StatusCode.ERROR
    # Each attempt is its own llm_call span: the first try and each re-prompt
    calls = named(spans, "llm_call")
    assert len(calls) == 1 + MAX_RE_PROMPTS
    for call in calls:
        assert call.status.status_code == StatusCode.ERROR
        assert "REPLY-MARKER" in everything(call)


def test_mock_runs_have_app_spans_and_no_provider_spans(
    start_client, exporter, monkeypatch
):
    client = start_client(
        env={
            "APP_ENV": "development",
            "MAIN_LLM_PROVIDER": "mock",
            "MAIN_LLM_MODEL": "mock-1",
        }
    )
    from app.config import get_server_settings

    get_server_settings.cache_clear()
    import app.services.estimation as service

    monkeypatch.setattr(service.llm.inner, "generate_delay", 0)

    post(client)

    spans = exporter.get_finished_spans()
    call = one(spans, "llm_call")
    assert parent_of(spans, call).name == "estimate"
    assert "retry_count" not in call.attributes
    assert not named(spans, AUTO_SPAN)


def test_health_checks_are_not_traced(start_app, exporter):
    with TestClient(start_app()) as client:
        assert client.get("/health").status_code == 200
        assert exporter.get_finished_spans() == ()

        # Other routes are still traced
        client.get("/openapi.json")
        assert exporter.get_finished_spans()
