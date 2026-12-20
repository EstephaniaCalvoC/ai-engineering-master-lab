"""Conversation sessions: the history sent to the LLM and the facts about the project.

Two structures that must stay apart:

- History is the `messages` array that travels to the LLM on each call. It is bounded
  (sliding window), so old turns are forgotten.
- Project metadata is the knowledge about the ongoing project. It is not part of the
  window: it is injected into the system prompt on every turn, so a fact survives even
  after the turn that stated it has left the window.

Sessions live in a dict inside the process. We accept the volatility at this stage: a
restart, a redeploy or a second worker loses (or does not see) every session, and nothing
bounds the dict's size or age. A database or Redis would fix both; it is not needed to
learn the pattern, and it is out of scope for this phase.
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal, TypedDict

from pydantic import BaseModel, Field

from app.config import get_service_settings

# One turn is a user message plus the assistant reply
DEFAULT_MAX_TURNS = 6


class Message(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class ProjectMetadata(BaseModel):
    """Facts about the project, kept apart from the history.

    Every field is optional: the first turn of a session knows nothing yet.
    """

    # The metadata goes into the system prompt of every turn, so each field has a ceiling:
    # a long or hostile value from the extractor cannot grow the prompt without limit.
    project_name: str | None = Field(default=None, max_length=100)
    assumed_team_size: int | None = Field(default=None, ge=1, le=1000)
    mentioned_technologies: list[str] = Field(default_factory=list, max_length=30)
    agreed_scope: str | None = Field(default=None, max_length=1000)

    def is_empty(self) -> bool:
        return not self.model_dump(exclude_defaults=True)

    def merge(self, new: "ProjectMetadata") -> "ProjectMetadata":
        """Return the metadata after a turn. A new non-empty value overwrites the old one,
        an empty one keeps it, and the technologies are united without duplicates (the
        comparison ignores case, and the first spelling is kept)."""
        technologies: dict[str, str] = {}
        for name in [*self.mentioned_technologies, *new.mentioned_technologies]:
            name = name.strip()
            if name:
                technologies.setdefault(name.casefold(), name)
        return ProjectMetadata(
            project_name=(new.project_name or "").strip() or self.project_name,
            assumed_team_size=new.assumed_team_size or self.assumed_team_size,
            mentioned_technologies=list(technologies.values())[:30],
            agreed_scope=(new.agreed_scope or "").strip() or self.agreed_scope,
        )


class ConversationHistory:
    """Messages of a session, limited to the last `max_turns` turns (sliding window).

    The system prompt is not stored here. It depends on the current project metadata, so
    `to_messages_list` receives it and puts it first on each call: it can never be pushed
    out of the window.
    """

    def __init__(self, max_turns: int = DEFAULT_MAX_TURNS) -> None:
        if max_turns < 1:
            raise ValueError("max_turns must be at least 1")
        self.max_turns = max_turns
        self._messages: list[Message] = []

    @property
    def messages(self) -> list[Message]:
        """A copy of the stored messages, without the system prompt."""
        return list(self._messages)

    @property
    def turn_count(self) -> int:
        return len(self._messages) // 2

    def add_turn(self, user: str, assistant: str) -> None:
        """Store a finished turn, then drop the oldest turns beyond the limit.

        Both messages are added together, so the window always holds whole pairs. A failed
        call must not be stored (the caller only calls this after a valid reply).
        """
        self._messages.append({"role": "user", "content": user})
        self._messages.append({"role": "assistant", "content": assistant})
        excess = len(self._messages) - 2 * self.max_turns
        if excess > 0:
            del self._messages[:excess]

    def to_messages_list(self, system_prompt: str, user_message: str) -> list[dict]:
        """The array for the LLM: system prompt, the window, then the new user message."""
        return [
            {"role": "system", "content": system_prompt},
            *self._messages,
            {"role": "user", "content": user_message},
        ]


@dataclass
class SavedTurn:
    """One turn the session saved, as the client needs it to reopen the conversation.

    Apart from the history on purpose: the history is trimmed by the window and holds the
    rendered prompt, while this keeps what the user wrote, the choices of the turn and the
    reply the user saw. It is only read to show the session again, never sent to the LLM.
    """

    text: str
    attachments: list[str]
    options: dict
    response: dict


def now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Session:
    session_id: str
    history: ConversationHistory
    metadata: ProjectMetadata = field(default_factory=ProjectMetadata)
    # Turns saved so far. Unlike the history length, the window never lowers it.
    turn_number: int = 0
    created_at: datetime = field(default_factory=now)
    updated_at: datetime = field(default_factory=now)
    # Every saved turn, oldest first. Unlike the history, the window does not trim it, so
    # it grows with the conversation: part of the volatility accepted in the docstring.
    turns: list[SavedTurn] = field(default_factory=list)
    # Two turns at once would interleave their writes to the history and the metadata
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class SessionStore:
    """In-process dict of sessions by id (see the module docstring for the trade-off)."""

    def __init__(self, max_turns: int = DEFAULT_MAX_TURNS) -> None:
        self.max_turns = max_turns
        self._sessions: dict[str, Session] = {}

    def create(self) -> Session:
        session = Session(
            session_id=str(uuid.uuid4()),
            history=ConversationHistory(self.max_turns),
        )
        self._sessions[session.session_id] = session
        return session

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def list_active(self) -> list[Session]:
        """The sessions with at least one saved turn, the latest worked on first. An empty
        session is not listed: there is nothing to go back to."""
        active = [session for session in self._sessions.values() if session.turns]
        return sorted(active, key=lambda session: session.updated_at, reverse=True)


@lru_cache
def get_session_store() -> SessionStore:
    """The one store of the process, built on first use so that importing this module
    does not read the settings. Tests call `cache_clear()` to start from an empty store."""
    return SessionStore(max_turns=get_service_settings().MAX_TURNS)
