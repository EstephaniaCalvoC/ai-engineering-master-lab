"""HTTP client for the backend. No Streamlit code, so it can be tested alone."""

import httpx

ESTIMATE_PATH = "/api/v1/estimate"
API_KEY_HEADER = "X-API-Key"
UNAUTHORIZED_MESSAGE = (
    "The backend rejected the app's API key. "
    "Check that BACKEND_API_KEY is the same for the frontend and the backend."
)
# The estimate arrives in one piece, so the read timeout covers the whole generation,
# including the backend's retries and fallback
ESTIMATE_TIMEOUT = httpx.Timeout(10.0, read=300.0)
# Where the backend says the estimate came from (S4-009, S4-012)
SOURCES = ("llm", "cache", "semantic_cache")


class ApiClientError(Exception):
    """A failed backend call. The message is safe to show to the user."""

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        # The backend's error code, such as string_too_short, when it sent one
        self.code = code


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
    try:
        with httpx.Client(
            base_url=base_url,
            headers={API_KEY_HEADER: api_key},
            timeout=ESTIMATE_TIMEOUT,
            transport=transport,
        ) as client:
            response = client.post(ESTIMATE_PATH, json=body)
        if response.status_code == httpx.codes.UNAUTHORIZED:
            raise ApiClientError(UNAUTHORIZED_MESSAGE, "unauthorized")
        if response.is_error:
            raise _http_error(response)
        result = response.json()
        # Checked here, so the app never gets a reply it cannot show
        if not _is_estimate(result):
            raise ValueError("unexpected estimate shape")
    except httpx.TimeoutException as exc:
        raise ApiClientError("The backend took too long to answer.") from exc
    except httpx.HTTPError as exc:
        raise ApiClientError(f"Could not reach the backend at {base_url}.") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ApiClientError("The backend sent an invalid reply.") from exc
    return result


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


def _http_error(response: httpx.Response) -> ApiClientError:
    """Build a readable error from a response with an error status."""
    code = None
    try:
        detail = response.json()["detail"]
        if isinstance(detail, list):
            # Validation errors (422), with the type of the first failing field
            code = detail[0].get("type") if detail else None
            detail = "; ".join(item["msg"] for item in detail)
        elif isinstance(detail, dict):
            # Input guardrail block (400): a stable reason and a readable message
            code = detail["reason"]
            detail = detail["message"]
    except (ValueError, KeyError, TypeError, AttributeError):
        detail = response.reason_phrase
    return ApiClientError(f"Request failed ({response.status_code}): {detail}", code)
