"""Refinement chat sessions, kept in memory.

The sessions live in one process: a restart drops them, and running several workers or
instances needs a shared store instead.
"""

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.services.llm import Message

# A session expires this long after its last successful round
SESSION_TTL_SECONDS = 60 * 60
# Bounds the memory used. When full, the session that has been idle longest is dropped.
MAX_SESSIONS = 100


@dataclass
class ChatSession:
    # Random and unguessable: whoever holds the ID can continue the conversation
    id: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    # The successful rounds, as alternating user and assistant messages
    messages: list[Message] = field(default_factory=list)
    # True once the model has written the project context
    closed: bool = False
    # True while a round is running, so two requests cannot change the history at once
    busy: bool = False
    expires_at: float = 0.0

    @property
    def completed_rounds(self) -> int:
        return sum(message["role"] == "assistant" for message in self.messages)

    @property
    def user_text_length(self) -> int:
        return sum(
            len(message["content"])
            for message in self.messages
            if message["role"] == "user"
        )


class ChatSessionStore:
    def __init__(
        self,
        ttl_seconds: float = SESSION_TTL_SECONDS,
        max_sessions: int = MAX_SESSIONS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._clock = clock
        # Ordered from the longest idle to the most recently saved
        self._sessions: dict[str, ChatSession] = {}

    def get(self, session_id: str) -> ChatSession | None:
        session = self._sessions.get(session_id)
        if session is None:
            return None
        if not session.busy and session.expires_at <= self._clock():
            del self._sessions[session_id]
            return None
        return session

    def save(self, session: ChatSession) -> None:
        now = self._clock()
        session.expires_at = now + self._ttl_seconds
        self._sessions.pop(session.id, None)
        expired = [
            key
            for key, other in self._sessions.items()
            if not other.busy and other.expires_at <= now
        ]
        for key in expired:
            del self._sessions[key]
        while len(self._sessions) >= self._max_sessions:
            del self._sessions[next(iter(self._sessions))]
        self._sessions[session.id] = session


session_store = ChatSessionStore()
