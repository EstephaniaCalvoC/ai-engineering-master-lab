import pytest

from app.config.pricing import ModelPrices
from app.services.llm import TokenUsage
from app.services.llm.cost import compute_cost

PRICES = ModelPrices(
    input=2.0,
    cache_read=0.1,
    cache_write=2.5,
    output=10.0,
    long_context={
        "above_input_tokens": 1000,
        "input": 4.0,
        "cache_read": 0.2,
        "cache_write": 5.0,
        "output": 15.0,
    },
)


def test_each_token_category_uses_its_own_price():
    cost = compute_cost(PRICES, TokenUsage(400, 300, 200, 100))

    assert cost.input == pytest.approx(0.0008)
    assert cost.cache_read == pytest.approx(0.00003)
    assert cost.cache_write == pytest.approx(0.0005)
    assert cost.output == pytest.approx(0.001)
    assert cost.total == pytest.approx(0.00233)


@pytest.mark.parametrize(
    "usage, input_price",
    [
        (TokenUsage(1000, 0, 0, 0), 2.0),
        (TokenUsage(1001, 0, 0, 0), 4.0),
        # Cached input counts toward the threshold
        (TokenUsage(1, 900, 100, 0), 4.0),
    ],
)
def test_long_context_prices_apply_above_the_threshold(usage, input_price):
    cost = compute_cost(PRICES, usage)

    assert cost.input == pytest.approx(usage.input * input_price / 1_000_000)


def test_cost_is_unknown_without_prices_or_usage():
    assert compute_cost(None, TokenUsage(1, 0, 0, 1)) is None
    assert compute_cost(PRICES, None) is None
