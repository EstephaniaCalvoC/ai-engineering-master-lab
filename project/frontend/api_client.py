"""HTTP client for the backend. No Streamlit code, so it can be tested alone."""

from urllib.parse import quote

import httpx

ESTIMATE_PATH = "/api/v1/estimate"
SESSIONS_PATH = "/api/v1/sessions"
API_KEY_HEADER = "X-API-Key"
UNAUTHORIZED_MESSAGE = (
    "The backend rejected the app's API key. "
    "Check that BACKEND_API_KEY is the same for the frontend and the backend."
)
# The estimate arrives in one piece, so the read timeout covers the whole generation,
# including the backend's retries and fallback
ESTIMATE_TIMEOUT = httpx.Timeout(10.0, read=300.0)
# Short calls: creating a session makes no LLM call
SESSION_TIMEOUT = httpx.Timeout(10.0)
# The code of the error for an id the backend does not know, so the app can open a new session
SESSION_NOT_FOUND = "session_not_found"
# Where the backend says the estimate came from (S4-009, S4-012)
SOURCES = ("llm", "cache", "semantic_cache")


class ApiClientError(Exception):
    """A failed backend call. The message is safe to show to the user."""

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        # The backend's error code, such as string_too_short, when it sent one
        self.code = code


def _call(
    base_url: str,
    *,
    path: str,
    api_key: str,
    transport: httpx.BaseTransport | None,
    timeout: httpx.Timeout,
    is_valid,
    method: str = "POST",
    **request_args,
) -> dict:
    """Call the backend (a POST unless `method` says otherwise) and return the JSON reply. Raises ApiClientError for a failed
    call, an unreachable backend, or a reply that `is_valid` rejects."""
    try:
        with httpx.Client(
            base_url=base_url,
            headers={API_KEY_HEADER: api_key},
            timeout=timeout,
            transport=transport,
        ) as client:
            response = client.request(method, path, **request_args)
        if response.status_code == httpx.codes.UNAUTHORIZED:
            raise ApiClientError(UNAUTHORIZED_MESSAGE, "unauthorized")
        if response.is_error:
            raise _http_error(response)
        result = response.json()
        # Checked here, so the app never gets a reply it cannot show
        if not is_valid(result):
            raise ValueError("unexpected reply shape")
    except httpx.TimeoutException as exc:
        raise ApiClientError("The backend took too long to answer.") from exc
    except httpx.HTTPError as exc:
        raise ApiClientError(f"Could not reach the backend at {base_url}.") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ApiClientError("The backend sent an invalid reply.") from exc
    return result


def create_estimate(
    base_url: str,
    *,
    description: str,
    project_type: str,
    detail_level: str,
    output_format: str,
    transport: httpx.BaseTransport | None = None,
    api_key: str,
) -> dict:
    """Ask the backend for an estimate of the project. Raises ApiClientError.

    `api_key` is the backend's BACKEND_API_KEY.
    """
    body = {
        "description": description,
        "project_type": project_type,
        "detail_level": detail_level,
        "output_format": output_format,
    }
    return _call(
        base_url,
        path=ESTIMATE_PATH,
        api_key=api_key,
        transport=transport,
        timeout=ESTIMATE_TIMEOUT,
        is_valid=_is_estimate,
        json=body,
    )


def create_session(
    base_url: str,
    *,
    api_key: str,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Open a conversation in the backend and return its `session_id` (S5-010-F).
    Raises ApiClientError."""
    result = _call(
        base_url,
        path=SESSIONS_PATH,
        api_key=api_key,
        transport=transport,
        timeout=SESSION_TIMEOUT,
        is_valid=lambda r: (
            isinstance(r, dict)
            and isinstance(r.get("session_id"), str)
            and bool(r["session_id"])
        ),
    )
    return result["session_id"]


def list_sessions(
    base_url: str,
    *,
    api_key: str,
    transport: httpx.BaseTransport | None = None,
) -> list[dict]:
    """The sessions that have an estimate, the latest worked on first. Each one is
    {"session_id", "project_name", "first_message", "turn_number", "updated_at", ...}.
    Raises ApiClientError."""
    result = _call(
        base_url,
        path=SESSIONS_PATH,
        method="GET",
        api_key=api_key,
        transport=transport,
        timeout=SESSION_TIMEOUT,
        is_valid=lambda r: (
            isinstance(r, dict)
            and isinstance(r.get("sessions"), list)
            and all(
                isinstance(row, dict)
                and isinstance(row.get("session_id"), str)
                and isinstance(row.get("first_message"), str)
                and isinstance(row.get("turn_number"), int)
                for row in r["sessions"]
            )
        ),
    )
    return result["sessions"]


def get_session(
    base_url: str,
    *,
    session_id: str,
    api_key: str,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """What the app needs to show a session again: `project_metadata`, `turn_number`,
    `conversation`, `options` and `estimates` (one reply for each saved turn, oldest
    first). Raises ApiClientError."""
    return _call(
        base_url,
        path=f"{SESSIONS_PATH}/{quote(session_id, safe='')}",
        method="GET",
        api_key=api_key,
        transport=transport,
        timeout=SESSION_TIMEOUT,
        is_valid=_is_session_detail,
    )


def create_session_estimate(
    base_url: str,
    *,
    session_id: str,
    transcript: str,
    project_type: str,
    detail_level: str,
    output_format: str,
    attachments: list[tuple[str, bytes, str]] | None = None,
    transport: httpx.BaseTransport | None = None,
    api_key: str,
) -> dict:
    """Send one turn of a conversation, as multipart/form-data. Raises ApiClientError.

    Each attachment is (filename, content, content type). The reply is an estimate plus
    `project_metadata` and `turn_number`.
    """
    data = {
        "transcript": transcript,
        "project_type": project_type,
        "detail_level": detail_level,
        "output_format": output_format,
    }
    files = [
        ("attachments", (name, content, content_type))
        for name, content, content_type in attachments or []
    ]
    return _call(
        base_url,
        # The id comes from the backend, but is quoted anyway so it cannot change the path
        path=f"{SESSIONS_PATH}/{quote(session_id, safe='')}/estimate",
        api_key=api_key,
        transport=transport,
        timeout=ESTIMATE_TIMEOUT,
        is_valid=_is_session_estimate,
        data=data,
        files=files or None,
    )


def _is_estimate(result) -> bool:
    if not isinstance(result, dict):
        return False
    estimate = result.get("estimation_output_data")
    if result.get("status") == "out_of_scope":
        # A message only: the backend sends no numbers for a description too vague to size
        return (
            isinstance(result.get("estimation"), str)
            and result.get("source") in SOURCES
            and estimate is None
        )
    return (
        isinstance(result.get("estimation"), str)
        and result.get("source") in SOURCES
        and isinstance(estimate, dict)
        and {"phases", "team", "duration", "contingency"} <= estimate.keys()
    )


def _is_session_estimate(result) -> bool:
    return (
        _is_estimate(result)
        and isinstance(result.get("project_metadata"), dict)
        and isinstance(result.get("turn_number"), int)
    )


def _is_session_detail(result) -> bool:
    if not isinstance(result, dict):
        return False
    conversation = result.get("conversation")
    estimates = result.get("estimates")
    return (
        isinstance(result.get("project_metadata"), dict)
        and isinstance(result.get("turn_number"), int)
        and isinstance(result.get("options"), dict)
        and isinstance(conversation, list)
        and isinstance(estimates, list)
        # One message and one reply for each saved turn, and at least one turn
        and len(conversation) == len(estimates) > 0
        and all(
            isinstance(message, dict)
            and isinstance(message.get("text"), str)
            and isinstance(message.get("attachments"), list)
            for message in conversation
        )
        # Only estimated turns are saved, so every reply has the numbers
        and all(
            _is_estimate(reply) and reply.get("status") != "out_of_scope"
            for reply in estimates
        )
    )


def _http_error(response: httpx.Response) -> ApiClientError:
    """Build a readable error from a response with an error status."""
    code = None
    try:
        detail = response.json()["detail"]
        if isinstance(detail, list):
            # Validation errors (422), with the type of the first failing field
            code = detail[0].get("type") if detail else None
            detail = "; ".join(item["msg"] for item in detail)
        elif isinstance(detail, dict) and "filename" in detail:
            # A bad attachment (413, 415, 422): the message names the file
            code = "attachment_error"
            detail = f"{detail['filename']}: {detail['message']}"
        elif isinstance(detail, dict):
            # Input guardrail block (400): a stable reason and a readable message
            code = detail["reason"]
            detail = detail["message"]
    except (ValueError, KeyError, TypeError, AttributeError):
        detail = response.reason_phrase
    if response.status_code == httpx.codes.NOT_FOUND:
        code = SESSION_NOT_FOUND
    return ApiClientError(f"Request failed ({response.status_code}): {detail}", code)
