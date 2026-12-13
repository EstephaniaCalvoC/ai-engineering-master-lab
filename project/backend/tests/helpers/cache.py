class FakeStore:
    """A dict standing in for Redis. Records the TTL of every write."""

    def __init__(self):
        self.data: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}

    def get(self, name: str) -> bytes | None:
        return self.data.get(name)

    def set(self, name: str, value: str, ex: int) -> bool:
        self.data[name] = value.encode("utf-8")
        self.ttls[name] = ex
        return True
