"""The traces of whole requests: real LiteLLM calls and its OpenInference instrumentor, a local fake
provider, and spans kept in memory. Nothing is sent to a provider or to Arize."""

import asyncio
import importlib
import json
import logging

import httpx2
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


def post(client, kind, body=None):
    path = "/api/v1/estimate" if kind == "estimate" else "/api/v1/estimate/chat"
    default = (
        estimate_body(TRANSCRIPTION)
        if kind == "estimate"
        else {"transcription": TRANSCRIPTION}
    )
    return client.post(path, json=body or default)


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
@pytest.mark.parametrize("kind", ["estimate", "chat"])
def test_span_tree_has_default_and_app_spans(
    start_client, exporter, caplog, main, kind
):
    client = start_client(main=main)

    with caplog.at_level(logging.INFO):
        response = post(client, kind)

    assert response.status_code == 200
    spans = exporter.get_finished_spans()
    parent_name = "estimate" if kind == "estimate" else "chat_round"
    auto = one(spans, AUTO_SPAN)
    call = one(spans, "llm_call")
    operation = one(spans, parent_name)
    assert parent_of(spans, auto) == call
    assert parent_of(spans, call) == operation
    http = ancestors(spans, operation)[-1]
    assert http.startswith("POST /api/v1/estimate")
    if kind == "estimate":
        assert parent_of(spans, operation).name == "fastapi.endpoint"
    assert len({span.context.trace_id for span in spans}) == 1

    request_id = response.headers["X-Request-ID"]
    for span in (one(spans, http), operation, call):
        assert span.attributes["request_id"] == request_id
    for span in (operation, call):
        assert span.attributes["openinference.span.kind"] == "CHAIN"
        assert span.attributes["operation"] == kind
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
    if kind == "chat":
        first = attributes["time_to_first_token_ms"]
        assert 0 <= first <= attributes["latency_ms"]
        assert log["time_to_first_token_ms"] == first
    else:
        assert "time_to_first_token_ms" not in attributes
        assert log["time_to_first_token_ms"] is None
    assert operation.attributes["latency_ms"] >= attributes["latency_ms"]


@pytest.mark.parametrize("main", ["anthropic", "openai"])
@pytest.mark.parametrize("kind", ["estimate", "chat"])
def test_traces_hold_full_content_and_no_keys_even_with_hide_settings(
    start_client, exporter, monkeypatch, auth_headers, main, kind
):
    for name in ("OPENINFERENCE_HIDE_INPUTS", "OPENINFERENCE_HIDE_OUTPUTS"):
        monkeypatch.setenv(name, "true")
    client = start_client(main=main)

    post(client, kind)

    spans = exporter.get_finished_spans()
    parent_name = "estimate" if kind == "estimate" else "chat_round"
    reply = "UI/UX design" if kind == "estimate" else "REPLY-MARKER"
    for name in (parent_name, "llm_call", AUTO_SPAN):
        text = everything(one(spans, name))
        assert "INPUT-MARKER" in text
        assert reply in text
    exported = " ".join(everything(span) for span in spans)
    assert PROVIDER_KEY not in exported
    assert auth_headers["X-API-Key"] not in exported


def test_chat_rounds_are_separate_traces_in_one_session(start_client, exporter):
    client = start_client()

    first = post(client, "chat")
    session_id = json.loads(first.text.split("data: ")[-1])["session_id"]
    post(client, "chat", {"session_id": session_id, "answer": "About 50 users"})

    spans = exporter.get_finished_spans()
    rounds = named(spans, "chat_round")
    assert [span.attributes["round"] for span in rounds] == [1, 2]
    assert [span.attributes["status"] for span in rounds] == ["questions"] * 2
    assert len({span.context.trace_id for span in rounds}) == 2
    in_session = [*rounds, *named(spans, "llm_call"), *named(spans, AUTO_SPAN)]
    assert len(in_session) == 6
    assert {span.attributes["session.id"] for span in in_session} == {session_id}


@pytest.mark.parametrize("kind", ["estimate", "chat"])
def test_retries_and_fallback_have_their_own_calls(
    start_client, exporter, provider, caplog, kind
):
    provider.failing = {"anthropic"}
    client = start_client(fallback="openai", retries=2)

    with caplog.at_level(logging.INFO):
        post(client, kind)

    spans = exporter.get_finished_spans()
    failed, succeeded = named(spans, "llm_call")
    parent = one(spans, "estimate" if kind == "estimate" else "chat_round")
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
@pytest.mark.parametrize("kind", ["estimate", "chat"])
def test_a_retry_that_succeeds_is_counted(start_client, exporter, provider, main, kind):
    provider.fail_next = 1
    client = start_client(main=main, retries=2)

    post(client, kind)

    spans = exporter.get_finished_spans()
    call = one(spans, "llm_call")
    assert call.attributes["retry_count"] == 1
    attempts = named(spans, AUTO_SPAN)
    assert [parent_of(spans, span) for span in attempts] == [call, call]
    assert [span.status.status_code for span in attempts] == [
        StatusCode.ERROR,
        StatusCode.OK,
    ]


@pytest.mark.parametrize("main", ["anthropic", "openai"])
def test_rejected_chat_reply_marks_the_round_as_failed(
    start_client, exporter, provider, caplog, main
):
    provider.chat_reply = "REPLY-MARKER without a status line"
    client = start_client(main=main)

    with caplog.at_level(logging.ERROR):
        post(client, "chat")

    spans = exporter.get_finished_spans()
    round_span = one(spans, "chat_round")
    assert round_span.status.status_code == StatusCode.ERROR
    assert round_span.attributes["error_type"] == "LLMInvalidResponse"
    call = one(spans, "llm_call")
    assert call.attributes["outcome"] == "cancelled"
    assert call.status.status_code == StatusCode.UNSET
    assert "REPLY-MARKER" in call.attributes["output.value"]
    # Abandoning the reply must close the provider's stream cleanly
    assert [r for r in caplog.records if r.name == "asyncio"] == []


def test_invalid_estimate_is_failed_with_the_error_in_the_trace(
    start_client, exporter, provider
):
    provider.estimate_reply = "REPLY-MARKER is not JSON"
    client = start_client()

    assert post(client, "estimate").status_code == 502

    spans = exporter.get_finished_spans()
    for name in ("estimate", "llm_call"):
        span = one(spans, name)
        assert span.status.status_code == StatusCode.ERROR
        assert "REPLY-MARKER" in everything(span)


def test_concurrent_chats_keep_their_own_spans(start_app, exporter, auth_headers):
    app = start_app()

    async def both():
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport, base_url="http://test", headers=auth_headers
        ) as client:
            body = {"transcription": TRANSCRIPTION}
            return await asyncio.gather(
                *(client.post("/api/v1/estimate/chat", json=body) for _ in range(5))
            )

    responses = asyncio.run(both())

    spans = exporter.get_finished_spans()
    rounds = named(spans, "chat_round")
    assert len(rounds) == len(responses) == 5
    assert len({span.attributes["session.id"] for span in rounds}) == 5
    autos = named(spans, AUTO_SPAN)
    assert len(autos) == 5
    for auto in autos:
        call = parent_of(spans, auto)
        round_span = parent_of(spans, call)
        assert (call.name, round_span.name) == ("llm_call", "chat_round")
        for span in (auto, call):
            assert span.context.trace_id == round_span.context.trace_id
            assert span.attributes["session.id"] == round_span.attributes["session.id"]
        assert call.attributes["request_id"] == round_span.attributes["request_id"]


@pytest.mark.parametrize("main", ["anthropic", "openai"])
def test_client_disconnect_ends_the_spans_as_cancelled(
    start_app, exporter, provider, auth_headers, main
):
    """Calls the app as a server does, and disconnects while the reply is streaming."""
    provider.chat_reply = "STATUS: questions\nREPLY-MARKER"
    provider.stream_pause = 1.0
    app = start_app(main=main)
    body = json.dumps({"transcription": TRANSCRIPTION}).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/estimate/chat",
        "raw_path": b"/api/v1/estimate/chat",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"content-type", b"application/json"),
            (b"x-api-key", auth_headers["X-API-Key"].encode()),
        ],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }

    async def disconnect_after_first_delta():
        first_delta = asyncio.Event()
        incoming = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            if incoming:
                return incoming.pop()
            await first_delta.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if b"event: delta" in message.get("body", b""):
                first_delta.set()

        await asyncio.wait_for(app(scope, receive, send), timeout=10)

    asyncio.run(disconnect_after_first_delta())

    spans = exporter.get_finished_spans()
    round_span = one(spans, "chat_round")
    call = one(spans, "llm_call")
    assert parent_of(spans, call) == round_span
    for span in (round_span, call):
        assert span.attributes["outcome"] == "cancelled"
        assert span.status.status_code == StatusCode.UNSET
    assert parent_of(spans, one(spans, AUTO_SPAN)) == call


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

    monkeypatch.setattr(service.llm.inner, "chunk_delay", 0)

    post(client, "chat")

    spans = exporter.get_finished_spans()
    call = one(spans, "llm_call")
    assert parent_of(spans, call).name == "chat_round"
    assert "retry_count" not in call.attributes
    assert not named(spans, AUTO_SPAN)


def test_health_checks_are_not_traced(start_app, exporter):
    with TestClient(start_app()) as client:
        assert client.get("/health").status_code == 200
        assert exporter.get_finished_spans() == ()

        # Other routes are still traced
        client.get("/openapi.json")
        assert exporter.get_finished_spans()
