from dataclasses import dataclass

from app.config.pricing import ModelPrices, Rates
from app.services.llm.base import TokenUsage

TOKENS_PER_PRICE_UNIT = 1_000_000
# Enough to show the cost of a single token of the cheapest model
USD_DECIMALS = 10


@dataclass(frozen=True)
class CallCost:
    """USD cost of one call, per token category."""

    input: float
    cache_read: float
    cache_write: float
    output: float
    total: float


def compute_cost(
    prices: ModelPrices | None, usage: TokenUsage | None
) -> CallCost | None:
    """None when the cost is unknown, so it is never reported as zero."""
    if prices is None or usage is None:
        return None
    rates: Rates = prices
    all_input = usage.input + usage.cache_read + usage.cache_write
    tier = prices.long_context
    if tier is not None and all_input > tier.above_input_tokens:
        rates = tier
    parts = (
        usage.input * rates.input,
        usage.cache_read * rates.cache_read,
        usage.cache_write * rates.cache_write,
        usage.output * rates.output,
    )
    return CallCost(
        *(round(part / TOKENS_PER_PRICE_UNIT, USD_DECIMALS) for part in parts),
        total=round(sum(parts) / TOKENS_PER_PRICE_UNIT, USD_DECIMALS),
    )
