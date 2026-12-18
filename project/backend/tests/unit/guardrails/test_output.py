import pytest

from app.guardrails.output import (
    OUT_OF_SCOPE_BELOW,
    is_out_of_scope,
    out_of_scope_message,
)
from tests.helpers.llm import sample_estimate


def with_confidence(pct: int):
    return sample_estimate().model_copy(update={"confidence_pct": pct})


@pytest.mark.parametrize(
    ("pct", "expected"),
    [
        (0, True),
        (OUT_OF_SCOPE_BELOW - 1, True),
        (OUT_OF_SCOPE_BELOW, False),
        (100, False),
    ],
)
def test_only_confidence_below_the_limit_is_out_of_scope(pct, expected):
    assert is_out_of_scope(with_confidence(pct)) is expected


def test_message_tells_the_user_what_to_add_and_has_no_numbers():
    estimate = with_confidence(10).model_copy(
        update={"confidence_reason": "The kind of product is not stated."}
    )

    message = out_of_scope_message(estimate)

    assert "The kind of product is not stated." in message
    assert "hours" not in message.replace("no hours were calculated", "")
