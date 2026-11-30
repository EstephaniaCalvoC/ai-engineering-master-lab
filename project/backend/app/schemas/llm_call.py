from typing import Literal

from pydantic import BaseModel, ConfigDict


class LLMCallRecord(BaseModel):
    """Metadata of one LLM call, which is one attempt on one provider.

    Used for the llm_call_* log, the llm_call span and the API. It reaches clients, so it
    never holds content: no prompt, messages, reply or error message. A new field must
    keep that rule. None means unknown, which is not the same as zero.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    model: str
    operation: str | None = None
    prompt_version: str | None = None
    request_id: str | None = None

    outcome: Literal["completed", "failed", "cancelled"]
    # The exception's class name only: its message can quote the reply
    error_type: str | None = None
    # The provider's HTTP status, when the call failed with one
    http_status: int | None = None

    latency_ms: int
    time_to_first_token_ms: int | None
    retry_count: int | None
    fallback_used: bool

    tokens_in: int | None
    tokens_cache_read: int | None
    tokens_cache_write: int | None
    tokens_out: int | None
    cache_hit: bool | None

    cost_input_usd: float | None
    cost_cache_read_usd: float | None
    cost_cache_write_usd: float | None
    cost_output_usd: float | None
    cost_usd: float | None
