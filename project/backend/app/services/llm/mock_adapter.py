"""Dry run adapter: invents replies without calling any provider (MAIN_LLM_PROVIDER=mock).

For running the app by hand, for example to try the frontend at no cost. Tests that need
exact replies use FakeAdapter in tests/helpers/llm.py instead.
"""

import asyncio
import random
import re
from collections.abc import AsyncIterator

from app.schemas.estimation import (
    Contingency,
    DurationRange,
    EstimationOutputData,
    Phase,
    Task,
    TeamMember,
)
from app.services.llm.base import (
    DEFAULT_MAX_RETRIES,
    LLMAdapter,
    LLMResult,
    Message,
    ModelT,
    StreamStats,
    TokenUsage,
)
from app.services.llm.errors import (
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
)
from app.services.sessions import ProjectMetadata

# Pauses that imitate a provider, so the client's loading and streaming states are visible
GENERATE_DELAY_SECONDS = 1.0
CHUNK_DELAY_SECONDS = 0.05

# The plain-text reply of stream(). Its line break is kept, as a provider's reply keeps it.
STREAM_REPLY = (
    "[MOCK] Invented reply, streamed piece by piece so the client's streaming state is visible.\n"
    "The text keeps its line breaks, as a provider's reply does.\n"
)

# A marker in the user's message makes the mock fail, to try the client's error states
ERROR_MARKERS: dict[str, type[Exception]] = {
    "[[mock:rate_limited]]": LLMRateLimited,
    "[[mock:unavailable]]": LLMUnavailable,
    "[[mock:invalid]]": LLMInvalidResponse,
}
# A marker that makes the estimate "too vague": low confidence, so the backend answers
# out_of_scope and the client shows how to add more detail
VAGUE_MARKER = "[[mock:vague]]"
VAGUE_CONFIDENCE_PCT = 20
# The line that opens each attachment in the text of a session turn (see attachments.py)
ATTACHMENT_MARKER = "--- attachment:"
# Streaming only: the reply stops partway with an error
MID_STREAM_MARKER = "[[mock:mid_stream]]"

# Technologies the mock metadata extractor recognizes in a message
KNOWN_TECHNOLOGIES = ("React", "Node.js", "Python", "PostgreSQL", "AWS", "Django")

# Each phase's tasks, with the role that does each one
PHASE_TASKS = {
    "Discovery": (
        ("Requirements workshop", "Project manager"),
        ("Technical design", "Tech lead"),
        ("Project plan", "Project manager"),
    ),
    "Design": (
        ("User flows", "Product designer"),
        ("Wireframes", "Product designer"),
        ("UI design", "Product designer"),
        ("Design system", "Product designer"),
    ),
    "Backend": (
        ("Data model", "Tech lead"),
        ("REST API", "Backend developer"),
        ("Authentication", "Backend developer"),
        ("Third-party integration", "Backend developer"),
    ),
    "Frontend": (
        ("App layout", "Frontend developer"),
        ("Forms and validation", "Frontend developer"),
        ("Dashboard", "Frontend developer"),
        ("API integration", "Full-stack developer"),
    ),
    "Quality": (
        ("Unit tests", "Backend developer"),
        ("End-to-end tests", "QA engineer"),
        ("Bug fixing", "Full-stack developer"),
    ),
    "Deployment": (
        ("CI/CD pipeline", "DevOps engineer"),
        ("Cloud setup", "DevOps engineer"),
        ("Monitoring", "DevOps engineer"),
    ),
}
CONTINGENCY_REASONS = (
    "Unclear integration details",
    "Data quality of the existing records",
    "Limited client availability",
)


class MockAdapter(LLMAdapter):
    """Returns random replies in the formats the services expect. It never uses the network."""

    provider = "mock"

    def __init__(
        self,
        model: str,
        api_key: str = "",
        max_output_tokens: int = 16_000,
        max_retries: int = DEFAULT_MAX_RETRIES,
        *,
        generate_delay: float = GENERATE_DELAY_SECONDS,
        chunk_delay: float = CHUNK_DELAY_SECONDS,
        seed: int | None = None,
    ):
        # api_key is accepted so the factory can build every adapter the same way
        super().__init__(model, max_output_tokens, max_retries)
        self.generate_delay = generate_delay
        self.chunk_delay = chunk_delay
        self._random = random.Random(seed)

    async def generate(
        self,
        system_prompt: str,
        user_message: str,
        response_model: type[ModelT],
        history: list[Message] | None = None,
    ) -> LLMResult[ModelT]:
        if response_model is ProjectMetadata:
            await asyncio.sleep(self.generate_delay)
            _raise_marked_error(user_message)
            return LLMResult(
                data=_invented_metadata(user_message),
                model=self.model,
                provider=self.provider,
                usage=_invented_usage(system_prompt + user_message, "{}"),
            )
        # Each response model needs its own builder: generic random data can break the
        # model's rules, such as min_weeks <= max_weeks
        if response_model is not EstimationOutputData:
            raise NotImplementedError(
                f"MockAdapter has no reply builder for {response_model.__name__}"
            )
        await asyncio.sleep(self.generate_delay)
        _raise_marked_error(user_message)
        estimate = self._random_estimate()
        if VAGUE_MARKER in user_message:
            estimate = estimate.model_copy(
                update={
                    "confidence_pct": VAGUE_CONFIDENCE_PCT,
                    "confidence_reason": "[MOCK] The description is too vague",
                }
            )
        else:
            estimate = _with_context(estimate, user_message, history or [])
        return LLMResult(
            data=estimate,
            model=self.model,
            provider=self.provider,
            usage=_invented_usage(
                system_prompt + user_message, estimate.model_dump_json()
            ),
        )

    async def stream(
        self,
        system_prompt: str,
        messages: list[Message],
        stats: StreamStats | None = None,
    ) -> AsyncIterator[str]:
        # Only the newest message is checked, so a marker can target any call
        user_message = messages[-1]["content"]
        _raise_marked_error(user_message)

        # Small pieces that keep all the whitespace, like a provider's tokens
        pieces = re.findall(r"\S+\s*", STREAM_REPLY)
        fail_at = len(pieces) // 2 if MID_STREAM_MARKER in user_message else None
        for index, piece in enumerate(pieces):
            if index == fail_at:
                raise LLMUnavailable("Mock error: the stream failed partway")
            await asyncio.sleep(self.chunk_delay)
            yield piece
        if stats is not None:
            prompt = system_prompt + "".join(item["content"] for item in messages)
            stats.usage = _invented_usage(prompt, STREAM_REPLY)

    def _random_estimate(self) -> EstimationOutputData:
        chosen = set(
            self._random.sample(list(PHASE_TASKS), k=self._random.randint(2, 4))
        )
        phases = [
            Phase(
                name=f"[MOCK] {name}",
                tasks=[
                    Task(name=task, role=role, hours=self._random.randrange(4, 41, 2))
                    for task, role in self._random.sample(
                        tasks, k=self._random.randint(1, 3)
                    )
                ],
                assumptions=[f"[MOCK] The scope of {name.lower()} does not change"],
            )
            # Filtering PHASE_TASKS keeps the phases in project order
            for name, tasks in PHASE_TASKS.items()
            if name in chosen
        ]
        # One entry for each role the tasks use, in the order they appear
        roles = dict.fromkeys(task.role for phase in phases for task in phase.tasks)
        team = [
            TeamMember(
                role=role,
                count=self._random.randint(1, 2),
                part_time=self._random.choice((True, False)),
            )
            for role in roles
        ]
        # The weeks are random too: they are not worked out from the team
        min_weeks = self._random.randint(2, 12)
        duration = DurationRange(
            min_weeks=min_weeks, max_weeks=min_weeks + self._random.randint(0, 4)
        )
        contingency = Contingency(
            percent=self._random.randrange(5, 26, 5),
            reason=f"[MOCK] {self._random.choice(CONTINGENCY_REASONS)}",
        )
        return EstimationOutputData(
            phases=phases,
            team=team,
            duration=duration,
            contingency=contingency,
            confidence_pct=80,
            confidence_reason="[MOCK] The description is clear enough",
        )


def _with_context(
    estimate: EstimationOutputData, user_message: str, history: list[Message]
) -> EstimationOutputData:
    """Makes the estimate show what the turn had: the hours grow with each earlier turn,
    and the attachments are named in an assumption. It is still invented, but a client
    can see that the second turn knew about the first and that the files arrived."""
    earlier_turns = len(history) // 2
    if earlier_turns:
        for phase in estimate.phases:
            for task in phase.tasks:
                task.hours += 4 * earlier_turns
    files = re.findall(
        rf"^{re.escape(ATTACHMENT_MARKER)} (.+?) ---$", user_message, re.MULTILINE
    )
    if files:
        estimate.phases[0].assumptions.append(
            f"[MOCK] Uses the attached file(s): {', '.join(files)}"
        )
    reason = f"[MOCK] Turn {earlier_turns + 1}"
    if files:
        reason += f", {len(files)} attachment(s)"
    return estimate.model_copy(
        update={"confidence_reason": f"{reason}: the description is clear enough"}
    )


def _invented_usage(prompt: str, reply: str) -> TokenUsage:
    # About four characters per token: enough to see the usage fields in a dry run
    return TokenUsage(
        input=len(prompt) // 4, cache_read=0, cache_write=0, output=len(reply) // 4
    )


def _raise_marked_error(user_message: str) -> None:
    for marker, error in ERROR_MARKERS.items():
        if marker in user_message:
            raise error(f"Mock error requested by {marker}")


def _invented_metadata(message: str) -> ProjectMetadata:
    """Metadata for the mock: the known technologies that the message names."""
    lowered = message.lower()
    return ProjectMetadata(
        mentioned_technologies=[
            name for name in KNOWN_TECHNOLOGIES if name.lower() in lowered
        ]
    )
