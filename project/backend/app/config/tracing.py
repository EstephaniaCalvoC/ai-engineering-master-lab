from functools import lru_cache

from arize.otel import Endpoint, register
from openinference.instrumentation import TraceConfig
from openinference.instrumentation.anthropic import AnthropicInstrumentor
from openinference.instrumentation.openai import OpenAIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config.env import ENV_FILE
from app.config.logger import get_logger

logger = get_logger(__name__)

_tracer_provider: TracerProvider | None = None

# Traces hold the full content. Values set here win over the OPENINFERENCE_HIDE_*
# variables, so those can't hide part of it.
FULL_CONTENT = TraceConfig(
    hide_llm_invocation_parameters=False,
    hide_llm_tools=False,
    hide_inputs=False,
    hide_outputs=False,
    hide_input_messages=False,
    hide_output_messages=False,
    hide_input_images=False,
    hide_input_text=False,
    hide_output_text=False,
    hide_prompts=False,
    hide_choices=False,
)


class TracingSettings(BaseSettings):
    # hide_input_in_errors keeps an API key out of validation errors
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    TRACING_ENABLED: bool = True
    ARIZE_SPACE_ID: str | None = None
    ARIZE_API_KEY: SecretStr | None = None
    ARIZE_PROJECT_NAME: str = "estimator-cag"
    ARIZE_COLLECTOR_ENDPOINT: str = Endpoint.ARIZE

    @field_validator("ARIZE_SPACE_ID", "ARIZE_API_KEY", mode="before")
    @classmethod
    def empty_to_none(cls, value):
        # An empty value in .env means "not set"
        return None if value == "" else value

    @property
    def is_configured(self) -> bool:
        return bool(
            self.TRACING_ENABLED
            and self.ARIZE_SPACE_ID
            and self.ARIZE_API_KEY
            and self.ARIZE_API_KEY.get_secret_value()
        )


@lru_cache
def get_tracing_settings() -> TracingSettings:
    return TracingSettings()


def configure_tracing() -> TracerProvider | None:
    """Register the Arize AX tracer provider and instrument LLM SDKs.

    Must run before any LLM client is instantiated. Returns None without
    registering when tracing is disabled or Arize credentials are not set.
    """
    global _tracer_provider
    if _tracer_provider is not None:
        return _tracer_provider

    settings = get_tracing_settings()
    if not settings.is_configured:
        logger.debug(
            "tracing_not_configured",
            tracing_enabled=settings.TRACING_ENABLED,
            space_id_set=bool(settings.ARIZE_SPACE_ID),
            api_key_set=bool(
                settings.ARIZE_API_KEY and settings.ARIZE_API_KEY.get_secret_value()
            ),
        )
        return None

    assert settings.ARIZE_SPACE_ID is not None
    assert settings.ARIZE_API_KEY is not None

    tracer_provider = register(
        space_id=settings.ARIZE_SPACE_ID,
        api_key=settings.ARIZE_API_KEY.get_secret_value(),
        project_name=settings.ARIZE_PROJECT_NAME,
        endpoint=settings.ARIZE_COLLECTOR_ENDPOINT,
        # Its banner is plain text, which would break the JSON logs
        verbose=False,
    )
    AnthropicInstrumentor().instrument(
        tracer_provider=tracer_provider, config=FULL_CONTENT
    )
    OpenAIInstrumentor().instrument(
        tracer_provider=tracer_provider, config=FULL_CONTENT
    )

    _tracer_provider = tracer_provider
    logger.info(
        "tracing_configured",
        project=settings.ARIZE_PROJECT_NAME,
        endpoint=settings.ARIZE_COLLECTOR_ENDPOINT,
    )
    return tracer_provider


def shutdown_tracing() -> None:
    """Flush buffered spans and shut down the active tracer provider."""
    global _tracer_provider
    if _tracer_provider is None:
        return
    _tracer_provider.force_flush()
    _tracer_provider.shutdown()
    _tracer_provider = None
