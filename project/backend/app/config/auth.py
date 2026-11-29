from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config.env import ENV_FILE

MIN_API_KEY_LENGTH = 32


class AuthSettings(BaseSettings):
    # hide_input_in_errors keeps the key out of validation errors
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    # The key clients send in the X-API-Key header. Required, also in the dry run.
    BACKEND_API_KEY: SecretStr

    @field_validator("BACKEND_API_KEY")
    @classmethod
    def must_be_a_strong_header_value(cls, value: SecretStr) -> SecretStr:
        key = value.get_secret_value()
        if len(key) < MIN_API_KEY_LENGTH:
            raise ValueError(f"must be at least {MIN_API_KEY_LENGTH} characters")
        # Printable ASCII without spaces, so every client can send it in a header
        if not all("!" <= char <= "~" for char in key):
            raise ValueError("must be printable ASCII without spaces")
        return value


@lru_cache
def get_auth_settings() -> AuthSettings:
    return AuthSettings()
