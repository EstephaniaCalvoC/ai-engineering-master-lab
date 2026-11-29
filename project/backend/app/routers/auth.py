import secrets
from typing import Annotated

from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader

from app.config import get_auth_settings

API_KEY_HEADER = "X-API-Key"

# auto_error=False, so a missing key gets the same reply as a wrong one
api_key_header = APIKeyHeader(name=API_KEY_HEADER, auto_error=False)


async def require_api_key(
    api_key: Annotated[str | None, Security(api_key_header)],
) -> None:
    """Reject a request without the backend API key. The received value is never logged."""
    expected = get_auth_settings().BACKEND_API_KEY.get_secret_value()
    # compare_digest takes the same time for any wrong key of the same length. It takes
    # bytes because it raises on non-ASCII text.
    if api_key is None or not secrets.compare_digest(
        api_key.encode(), expected.encode()
    ):
        # Same shape as a validation error, so clients read one format
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=[{"type": "unauthorized", "msg": "Missing or invalid API key."}],
            headers={"WWW-Authenticate": "APIKey"},
        )
