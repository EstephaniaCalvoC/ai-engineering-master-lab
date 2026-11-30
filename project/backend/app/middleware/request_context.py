import json
import re
import time
import uuid

import structlog
from opentelemetry import trace

from app.config.logger import get_logger

logger = get_logger(__name__)

HEADER_NAME = "X-Request-ID"
_HEADER_KEY = HEADER_NAME.lower().encode()
# The standard 36-character form. uuid.UUID() also accepts braces, urn: and no hyphens.
_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
# Polled by health checks, so their request logs would drown the others
_QUIET_PATHS = frozenset({"/health"})


class RequestContextMiddleware:
    """Give every request an ID, add it to its logs and response, and log the result.

    A client may send its own ID in X-Request-ID. It must be a UUID, or the request is
    rejected with 400. This is a plain ASGI middleware, so a streamed response is logged
    when the stream ends.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        sent_ids = [value for key, value in scope["headers"] if key == _HEADER_KEY]
        request_id = None
        if len(sent_ids) == 1:
            candidate = sent_ids[0].decode("latin-1")
            if _UUID.fullmatch(candidate):
                request_id = candidate
        invalid = bool(sent_ids) and request_id is None
        if request_id is None:
            request_id = str(uuid.uuid4())

        # Not unbound at the end: each request clears it here, and Uvicorn's log of an
        # unhandled exception, written after this middleware, keeps the ID
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        # FastAPI's HTTP span, which is current here when tracing is on
        trace.get_current_span().set_attribute("request_id", request_id)

        # Stays 500 if the app fails before it starts a response
        status_code = 500

        async def send_with_id(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != _HEADER_KEY
                ]
                headers.append((_HEADER_KEY, request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            if invalid:
                # The rejected value is not logged or echoed
                await _reject(send_with_id)
            else:
                await self.app(scope, receive, send_with_id)
        finally:
            log = logger.debug if scope["path"] in _QUIET_PATHS else logger.info
            log(
                "request_completed",
                method=scope["method"],
                path=scope["path"],
                status=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )


async def _reject(send) -> None:
    # Same shape as a validation error, so clients read one format
    body = json.dumps(
        {
            "detail": [
                {"type": "invalid_request_id", "msg": f"{HEADER_NAME} must be a UUID"}
            ]
        }
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 400,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
