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

# Pauses that imitate a provider, so the client's loading and streaming states are visible
GENERATE_DELAY_SECONDS = 1.0
CHUNK_DELAY_SECONDS = 0.05

# Heading of FINAL_ROUND_NOTICE in app/services/refinement.py, which cannot be imported
# here without a circular import. A test fails if the two stop matching.
FINAL_ROUND_MARKER = "## Final round notice"

# A marker in the user's message makes the mock fail, to try the client's error states
ERROR_MARKERS: dict[str, type[Exception]] = {
    "[[mock:rate_limited]]": LLMRateLimited,
    "[[mock:unavailable]]": LLMUnavailable,
    "[[mock:invalid]]": LLMInvalidResponse,
}
# Streaming only: the reply stops partway with an error
MID_STREAM_MARKER = "[[mock:mid_stream]]"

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

QUESTIONS = (
    "How many users do you expect, and how many at the same time?",
    "Which platforms must the product run on: web, iOS or Android?",
    "Which external systems does it need to integrate with?",
    "Is there data to migrate from an existing system?",
    "Is there a fixed deadline or budget?",
    "Are there security or regulatory requirements?",
    "What is explicitly out of scope for the first release?",
)

CONTEXT_SECTIONS = {
    "Goal": (
        "Replace a manual process with a web application.",
        "Let customers serve themselves online.",
    ),
    "Scope": (
        "- User accounts and roles\n- Dashboard with reports\n- Email notifications",
        "- Product catalogue\n- Online booking\n- Admin back office",
    ),
    "Users": (
        "About 50 internal users.",
        "Around 5,000 customers and 10 administrators.",
    ),
    "Integrations": (
        "A payment provider and an email service.",
        "An existing CRM through its REST API.",
    ),
    "Constraints": (
        "Web only. First release in four months.",
        "Personal data must stay in the EU.",
    ),
    "Assumptions": (
        "- The client provides the content.\n- No data migration is needed.",
        "- One language only.\n- A product owner is available every week.",
    ),
}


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
        self, system_prompt: str, user_message: str, response_model: type[ModelT]
    ) -> LLMResult[ModelT]:
        # Each response model needs its own builder: generic random data can break the
        # model's rules, such as min_weeks <= max_weeks
        if response_model is not EstimationOutputData:
            raise NotImplementedError(
                f"MockAdapter has no reply builder for {response_model.__name__}"
            )
        await asyncio.sleep(self.generate_delay)
        _raise_marked_error(user_message)
        estimate = self._random_estimate()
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
        # Only the newest message is checked, so a marker can target any round
        user_message = messages[-1]["content"]
        _raise_marked_error(user_message)

        # Questions on the first round; the context once the user has answered
        answered = any(message["role"] == "assistant" for message in messages)
        if answered or FINAL_ROUND_MARKER in system_prompt:
            reply = f"STATUS: context\n{self._random_context()}"
        else:
            reply = f"STATUS: questions\n{self._random_questions()}"

        # Small pieces that keep all the whitespace, like a provider's tokens
        pieces = re.findall(r"\S+\s*", reply)
        fail_at = len(pieces) // 2 if MID_STREAM_MARKER in user_message else None
        for index, piece in enumerate(pieces):
            if index == fail_at:
                raise LLMUnavailable("Mock error: the stream failed partway")
            await asyncio.sleep(self.chunk_delay)
            yield piece
        if stats is not None:
            prompt = system_prompt + "".join(item["content"] for item in messages)
            stats.usage = _invented_usage(prompt, reply)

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
            phases=phases, team=team, duration=duration, contingency=contingency
        )

    def _random_questions(self) -> str:
        questions = self._random.sample(QUESTIONS, k=self._random.randint(2, 5))
        numbered = "\n".join(f"{n}. {text}" for n, text in enumerate(questions, 1))
        return f"[MOCK] Please answer these questions:\n\n{numbered}"

    def _random_context(self) -> str:
        sections = "\n\n".join(
            f"## {heading}\n{self._random.choice(options)}"
            for heading, options in CONTEXT_SECTIONS.items()
        )
        return f"[MOCK] Invented project context.\n\n{sections}"


def _invented_usage(prompt: str, reply: str) -> TokenUsage:
    # About four characters per token: enough to see the usage fields in a dry run
    return TokenUsage(
        input=len(prompt) // 4, cache_read=0, cache_write=0, output=len(reply) // 4
    )


def _raise_marked_error(user_message: str) -> None:
    for marker, error in ERROR_MARKERS.items():
        if marker in user_message:
            raise error(f"Mock error requested by {marker}")
