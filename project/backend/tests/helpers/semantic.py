import math
from typing import Any


class FakeEmbedder:
    """Maps a text to a vector set by the test. Records every text it embeds."""

    def __init__(self, vectors: dict[str, list[float]], error: Exception | None = None):
        self.vectors = vectors
        self.error = error
        self.texts: list[str] = []

    async def embed(self, text: str) -> list[float]:
        self.texts.append(text)
        if self.error:
            raise self.error
        return self.vectors[text]


class FakeIndex:
    """A list standing in for RedisVL's SemanticCache. Matches the bucket tag and ranks by
    cosine distance, like Redis does."""

    def __init__(self, error: Exception | None = None):
        self.entries: list[dict[str, Any]] = []
        self.error = error
        self.check_kwargs: list[dict[str, Any]] = []

    async def acheck(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.check_kwargs.append(kwargs)
        if self.error:
            raise self.error
        wanted = str(kwargs["filter_expression"])
        found = [
            {
                **entry,
                "vector_distance": cosine_distance(kwargs["vector"], entry["vector"]),
            }
            for entry in self.entries
            if entry["filters"]["bucket"] in wanted
        ]
        found.sort(key=lambda entry: entry["vector_distance"])
        return found[: kwargs["num_results"]]

    async def astore(self, **kwargs: Any) -> str:
        if self.error:
            raise self.error
        self.entries.append(kwargs)
        return "key"


def cosine_distance(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return 1 - dot / (math.hypot(*a) * math.hypot(*b))
