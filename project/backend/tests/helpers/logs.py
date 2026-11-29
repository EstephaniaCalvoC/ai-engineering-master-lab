def events_named(caplog, name: str) -> list[dict]:
    """The fields of every captured structlog event called `name`.

    structlog hands each record to the logging module with the event dict as its message,
    after content has already been filtered.
    """
    return [
        record.msg
        for record in caplog.records
        if isinstance(record.msg, dict) and record.msg.get("event") == name
    ]
