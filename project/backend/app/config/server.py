from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config.env import ENV_FILE


class ServerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # Production by default, so a deployment that forgets APP_ENV never logs client content
    APP_ENV: Literal["development", "production"] = "production"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    HOST: str = "127.0.0.1"
    PORT: int = 8001

    @property
    def log_content(self) -> bool:
        """Whether prompts, transcriptions and replies may be written to the logs."""
        return self.APP_ENV == "development" and self.LOG_LEVEL == "DEBUG"


@lru_cache
def get_server_settings() -> ServerSettings:
    return ServerSettings()
