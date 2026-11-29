from app.services.chat_sessions import ChatSession, ChatSessionStore


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_session_expires_after_the_ttl_from_its_last_save():
    clock = Clock()
    store = ChatSessionStore(ttl_seconds=10, clock=clock)
    session = ChatSession()
    store.save(session)

    clock.now = 9
    store.save(session)
    clock.now = 18
    assert store.get(session.id) is session
    clock.now = 19
    assert store.get(session.id) is None


def test_full_store_drops_the_longest_idle_session():
    store = ChatSessionStore(max_sessions=2)
    first, second, third = ChatSession(), ChatSession(), ChatSession()
    store.save(first)
    store.save(second)
    store.save(first)

    store.save(third)

    assert store.get(second.id) is None
    assert store.get(first.id) is first
    assert store.get(third.id) is third
