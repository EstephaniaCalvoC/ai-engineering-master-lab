"""HTTP client for the backend. No Streamlit code, so it can be tested alone."""

import json
from collections.abc import Iterable, Iterator

import httpx

CHAT_PATH = "/api/v1/estimate/chat"
ESTIMATE_PATH = "/api/v1/estimate"
API_KEY_HEADER = "X-API-Key"
UNAUTHORIZED_MESSAGE = (
    "The backend rejected the app's API key. "
    "Check that BACKEND_API_KEY is the same for the frontend and the backend."
)
# The read timeout is the longest allowed silence between two chunks, not the whole reply
TIMEOUT = httpx.Timeout(10.0, read=120.0)
# The estimate arrives in one piece, so the read timeout covers the whole generation,
# including the backend's retries and fallback
ESTIMATE_TIMEOUT = httpx.Timeout(10.0, read=300.0)


class ChatClientError(Exception):
    """A failed backend call. The message is safe to show to the user."""

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        # The backend's error code, such as session_not_found, when it sent one
        self.code = code


def parse_sse(lines: Iterable[str]) -> Iterator[tuple[str, dict]]:
    """Turn Server-Sent Events lines into (event name, JSON data) pairs.

    An event ends at a blank line. Comment lines, such as keep-alive pings, are skipped.
    """
    event = "message"
    data: list[str] = []
    for line in lines:
        if not line:
            if data:
                yield event, json.loads("\n".join(data))
            event, data = "message", []
            continue
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)


class ChatStream:
    """One chat round. Iterate to get the reply text; `final` is set when the stream ends.

    The backend keeps the conversation, so only the new message is sent. Without a
    session_id the message is the transcription, which starts a conversation. With one,
    it is the answer that continues it. `api_key` is the backend's BACKEND_API_KEY.
    """

    def __init__(
        self,
        base_url: str,
        message: str,
        session_id: str | None = None,
        transport: httpx.BaseTransport | None = None,
        *,
        api_key: str,
    ):
        self.final: dict | None = None
        self._headers = {API_KEY_HEADER: api_key}
        self._base_url = base_url
        self._body = (
            {"transcription": message}
            if session_id is None
            else {"session_id": session_id, "answer": message}
        )
        self._transport = transport

    def __iter__(self) -> Iterator[str]:
        try:
            with (
                httpx.Client(
                    base_url=self._base_url,
                    headers=self._headers,
                    timeout=TIMEOUT,
                    transport=self._transport,
                ) as client,
                client.stream("POST", CHAT_PATH, json=self._body) as response,
            ):
                if response.status_code == httpx.codes.UNAUTHORIZED:
                    # Fixed text, so nothing from the reply reaches the screen
                    raise ChatClientError(UNAUTHORIZED_MESSAGE, "unauthorized")
                if response.is_error:
                    response.read()
                    raise _http_error(response)
                for event, data in parse_sse(response.iter_lines()):
                    if event == "delta":
                        yield data["text"]
                    elif event == "final":
                        self.final = data
                    elif event == "error":
                        raise ChatClientError(data["message"], data.get("code"))
        except httpx.TimeoutException as exc:
            raise ChatClientError("The backend took too long to answer.") from exc
        except httpx.HTTPError as exc:
            raise ChatClientError(
                f"Could not reach the backend at {self._base_url}."
            ) from exc
        except (ValueError, KeyError) as exc:
            raise ChatClientError("The backend sent an invalid reply.") from exc

        if self.final is None:
            raise ChatClientError("The reply was cut off before it finished.")


def create_estimate(
    base_url: str,
    project_context: str,
    transport: httpx.BaseTransport | None = None,
    *,
    api_key: str,
) -> dict:
    """Create the estimate from the refined project context. Raises ChatClientError."""
    try:
        with httpx.Client(
            base_url=base_url,
            headers={API_KEY_HEADER: api_key},
            timeout=ESTIMATE_TIMEOUT,
            transport=transport,
        ) as client:
            # The backend still names this field "transcription" (S3-027-B is pending)
            response = client.post(
                ESTIMATE_PATH, json={"transcription": project_context}
            )
        if response.status_code == httpx.codes.UNAUTHORIZED:
            raise ChatClientError(UNAUTHORIZED_MESSAGE, "unauthorized")
        if response.is_error:
            raise _http_error(response)
        result = response.json()
        # Checked here, so the app never gets a reply it cannot show
        if not (
            isinstance(result["estimation"], str)
            and {"phases", "team", "duration", "contingency"}
            <= result["estimation_output_data"].keys()
        ):
            raise ValueError("unexpected estimate shape")
    except httpx.TimeoutException as exc:
        raise ChatClientError("The backend took too long to answer.") from exc
    except httpx.HTTPError as exc:
        raise ChatClientError(f"Could not reach the backend at {base_url}.") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ChatClientError("The backend sent an invalid reply.") from exc
    return result


def _http_error(response: httpx.Response) -> ChatClientError:
    """Build a readable error from a response sent before the stream started."""
    code = None
    try:
        detail = response.json()["detail"]
        if isinstance(detail, list):
            # Validation errors (422) and rejected rounds (404, 409)
            code = detail[0].get("type") if detail else None
            detail = "; ".join(item["msg"] for item in detail)
    except (ValueError, KeyError, TypeError, AttributeError):
        detail = response.reason_phrase
    return ChatClientError(f"Request failed ({response.status_code}): {detail}", code)
