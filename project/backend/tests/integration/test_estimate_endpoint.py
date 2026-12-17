"""Full path with each provider: router, service and provider (TST-001).

Calls the real provider and costs money. Run by hand with:

    uv run --env-file tests/integration/.env.integration pytest tests/integration/test_estimate_endpoint.py --run-integration

tests/integration/.env.integration only needs the provider API keys (secrets). Each test
configures its service settings through the `make_client` fixture in
tests/integration/conftest.py, which sets the env vars and reloads the service module.
"""

import pytest

from app.schemas.estimation import EstimationResponse
from tests.helpers.llm import estimate_body


@pytest.mark.parametrize(
    "provider, model, key_variable",
    [
        ("openai", "gpt-6-luna", "OPENAI_API_KEY"),
        ("anthropic", "claude-haiku-5-5", "ANTHROPIC_API_KEY"),
    ],
)
def test_estimate_returns_structured_estimate_from_the_provider(
    make_client, sample_description, provider, model, key_variable
):
    client = make_client(
        MAIN_LLM_PROVIDER=provider,
        MAIN_LLM_MODEL=model,
        MAIN_PROVIDER_API_KEY=key_variable,
    )

    response = client.post("/api/v1/estimate", json=estimate_body(sample_description))

    assert response.status_code == 200, response.text
    body = EstimationResponse.model_validate(response.json())
    assert body.provider == provider
    assert body.model == model
    assert body.system_prompt_version
    assert body.source == "llm"
    assert body.output_format == "narrative"
    assert body.detail_level == "detailed"
    assert body.fallback_used is False

    assert body.estimation.startswith("## Estimate")
    print(body.estimation)

    estimate = body.estimation_output_data
    assert estimate.phases
    assert estimate.team
    assert estimate.contingency.reason
    assert estimate.total_hours > 0
