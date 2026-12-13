import pytest

from metadata import (
    ESTIMATION,
    UNKNOWN,
    attempt_title,
    call_sections,
    format_cost,
    format_count,
    format_ms,
    format_source,
    history_entry,
    markdown_table,
    step_entries,
    totals,
)


def call(**values) -> dict:
    return {"provider": "openai", "model": "m", "outcome": "completed", **values}


def reply(source: str = "llm", llm_calls: list | None = None, **fields) -> dict:
    """A reply of the estimate endpoint, with the fields the panel reads."""
    return {
        "source": source,
        "model": "m",
        "provider": "p",
        "system_prompt_version": "v1",
        "llm_calls": [] if llm_calls is None else llm_calls,
        **fields,
    }


@pytest.mark.parametrize(
    "response",
    [{}, {"source": None}, {"source": "fallback"}],
)
def test_reply_without_a_known_source_adds_no_entry(response):
    assert history_entry(response) is None


def test_cache_hit_is_recorded_with_no_calls():
    entry = history_entry(reply(source="cache"))

    assert entry == {
        "step": ESTIMATION,
        "source": "cache",
        "model": "m",
        "provider": "p",
        "prompt_version": "v1",
        "llm_calls": [],
    }


def test_llm_answer_keeps_its_calls():
    entry = history_entry(reply(llm_calls=[call(latency_ms=1)]))

    assert entry["source"] == "llm"
    assert entry["llm_calls"] == [call(latency_ms=1)]


@pytest.mark.parametrize(
    ("llm_calls", "kept"),
    [
        (None, []),
        ("bad", []),
        ({"not": "a list"}, []),
        (["bad", call(latency_ms=1)], [call(latency_ms=1)]),
    ],
)
def test_calls_that_are_not_records_are_dropped(llm_calls, kept):
    entry = history_entry(reply(llm_calls=llm_calls))

    assert entry["llm_calls"] == kept


def test_entries_keep_their_order_and_source():
    history = [
        history_entry(reply(llm_calls=[call(latency_ms=1)])),
        history_entry(reply(source="cache")),
        history_entry(reply(llm_calls=[call(latency_ms=3)])),
    ]

    estimations = step_entries(history, ESTIMATION)

    assert [entry["source"] for entry in estimations] == ["llm", "cache", "llm"]


def test_format_source_labels_the_known_sources():
    assert (format_source("llm"), format_source("cache")) == ("LLM", "Cache")
    assert format_source(None) == UNKNOWN
    assert format_source("fallback") == UNKNOWN


def test_unknown_is_not_shown_as_zero():
    assert (format_count(None), format_cost(None), format_ms(None)) == (UNKNOWN,) * 3
    assert (format_count(0), format_cost(0.0)) == ("0", "$0.000000")


def test_formats():
    assert format_count(12345) == "12,345"
    assert format_cost(0.00405) == "$0.004050"
    assert (format_ms(999), format_ms(1530)) == ("999 ms", "1.53 s")


def test_totals_cover_every_attempt_and_say_what_is_missing():
    # The second action fell back: its failed attempt has no usage or cost
    entries = [
        {"llm_calls": [call(latency_ms=500, tokens_in=100, cost_usd=0.001)]},
        {
            "llm_calls": [
                call(latency_ms=300, tokens_in=None, cost_usd=None),
                call(latency_ms=400, tokens_in=50, cost_usd=0.002),
            ]
        },
    ]

    rows = dict(totals(entries))

    assert rows["LLM calls"] == "3"
    assert rows["Time in LLM calls"] == "1.20 s"
    assert rows["Input tokens (not cached)"] == "150 (+ 1 unknown)"
    assert rows["Cost (USD)"] == "$0.003000 (+ 1 unknown)"
    # No call reports it, so there is no number at all
    assert rows["Output tokens"] == UNKNOWN


def test_cache_hits_total_to_zero_not_unknown():
    # A cache hit made no calls, so nothing is missing from the totals
    rows = dict(totals([history_entry(reply(source="cache"))]))

    assert rows == {
        "LLM calls": "0",
        "Time in LLM calls": "0 ms",
        "Input tokens (not cached)": "0",
        "Cache read tokens": "0",
        "Cache write tokens": "0",
        "Output tokens": "0",
        "Cost (USD)": "$0.000000",
    }


def test_sections_show_errors_only_when_there_are_some():
    assert [title for title, _ in call_sections(call())] == [
        "Performance",
        "Tokens and cache",
        "Cost (USD)",
        "Request",
    ]

    failed = call_sections(call(error_type="LLMUnavailable", http_status=503))

    assert failed[0] == (
        "Error",
        [("Error", "LLMUnavailable"), ("HTTP status", "503")],
    )


def test_attempt_title_marks_the_fallback():
    assert attempt_title(call()) == "openai / m · completed"
    assert attempt_title(call(fallback_used=True)).endswith("· fallback")


def test_table_keeps_short_values_on_one_line():
    assert markdown_table([("Latency", "6.38 s")]).endswith("| 6.38 s |")


def test_table_escapes_pipes():
    assert markdown_table([("Model", "a|b")]).endswith("| Model | a\\|b |")
