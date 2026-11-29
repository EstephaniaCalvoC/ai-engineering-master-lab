"""Models the service accepts, per provider.

Adding one is a code change, because it has to be tested with its adapter. Each model also
needs prices in the price file (see app/config/pricing.py).
"""

ALLOWED_MODELS: dict[str, tuple[str, ...]] = {
    "anthropic": ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"),
    "openai": ("gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-astra"),
}
