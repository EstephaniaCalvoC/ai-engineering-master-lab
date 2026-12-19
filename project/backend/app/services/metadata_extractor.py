"""Metadata extractor (S5-009-B, decision D2): a second LLM call after each session turn
that reads the user's message and returns the project facts, validated by Pydantic.

Why an LLM and not regexes: the facts come in free text ("we are three devs, mostly React")
and the estimate is already a structured object that holds none of them. The cost is one
extra call per turn.

It fails open: an extraction is a convenience, so when it fails the turn is still served
with the old metadata and a warning is logged.
"""

from pydantic import ValidationError

from app.config.logger import get_logger
from app.prompts.loader import check_metadata_prompt_version, render_metadata_prompt
from app.schemas.llm_call import LLMCallRecord
from app.services.llm import LLMAdapter, LLMError
from app.services.sessions import ProjectMetadata

logger = get_logger(__name__)

# Loaded at import, so a missing template fails at startup
check_metadata_prompt_version()


async def extract_metadata(
    adapter: LLMAdapter,
    current: ProjectMetadata,
    user_message: str,
    calls: list[LLMCallRecord | None],
) -> ProjectMetadata:
    """Return `current` merged with the facts of `user_message`. On any failure, return
    `current` unchanged. The call record is added to `calls`, so its cost is reported."""
    system_prompt, user_prompt = render_metadata_prompt(current, user_message)
    try:
        result = await adapter.generate(system_prompt, user_prompt, ProjectMetadata)
    except (LLMError, ValidationError) as exc:
        # Only the error type: a message can quote the reply or the user's text
        logger.warning(
            "metadata_extraction_failed",
            provider=adapter.provider,
            model=adapter.model,
            error_type=type(exc).__name__,
        )
        calls.append(getattr(exc, "call", None))
        return current
    calls.append(result.call)
    return current.merge(result.data)
