"""Output guardrail: an estimate the model itself rates as unreliable is not shown.

The model reports `confidence_pct`. Below OUT_OF_SCOPE_BELOW the description is too vague
for a number to mean anything, so the user gets a message asking for more detail. This
filter never raises: it only decides what is served.
"""

from app.schemas.estimation import EstimationOutputData

# Confidence under this value (percent) makes the answer "out of scope"
OUT_OF_SCOPE_BELOW = 30


def is_out_of_scope(estimate: EstimationOutputData) -> bool:
    return estimate.confidence_pct < OUT_OF_SCOPE_BELOW


def out_of_scope_message(estimate: EstimationOutputData) -> str:
    return (
        "## Out of scope\n\n"
        "The description is too vague to give a reliable estimate, so no hours were "
        "calculated.\n\n"
        f"{estimate.confidence_reason}\n\n"
        "Add more detail and try again."
    )
