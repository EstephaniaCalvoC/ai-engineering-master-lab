from functools import partial

from app.services.llm.base import DEFAULT_MAX_RETRIES, LLMAdapter
from app.services.llm.litellm_adapter import LiteLLMAdapter
from app.services.llm.mock_adapter import MockAdapter

# Keys must match the values allowed by MainLLMProviderName in app/config/service.py.
_ADAPTERS = {
    "anthropic": partial(LiteLLMAdapter, "anthropic"),
    "openai": partial(LiteLLMAdapter, "openai"),
    MockAdapter.provider: MockAdapter,
}


def build_adapter(
    provider: str,
    model: str,
    api_key: str,
    max_output_tokens: int,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> LLMAdapter:
    adapter = _ADAPTERS.get(provider)
    if adapter is None:
        # Settings already reject unknown providers; this guards direct callers.
        raise ValueError(f"Unsupported LLM provider: {provider}")
    return adapter(
        model=model,
        api_key=api_key,
        max_output_tokens=max_output_tokens,
        max_retries=max_retries,
    )
