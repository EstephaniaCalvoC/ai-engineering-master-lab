import pytest

from metadata import (
    ESTIMATION,
    REFINEMENT,
    UNKNOWN,
    attempt_title,
    call_sections,
    format_cost,
    format_count,
    format_ms,
    history_entry,
    markdown_table,
    step_entries,
    totals,
)


def call(**values) -> dict:
    return {"provider": "openai", "model": "m", "outcome": "completed", **values}


@pytest.mark.parametrize(
    "response",
    [{}, {"llm_calls": None}, {"llm_calls": []}, {"llm_calls": ["bad"]}],
)
def test_reply_without_call_metadata_adds_no_entry(response):
    assert history_entry(REFINEMENT, response) is None


def test_entries_are_grouped_by_step_in_order():
    history = [
        history_entry(REFINEMENT, {"llm_calls": [call(latency_ms=1)]}),
        history_entry(ESTIMATION, {"llm_calls": [call(latency_ms=2)]}),
        history_entry(REFINEMENT, {"llm_calls": [call(latency_ms=3)]}),
    ]

    refinement = step_entries(history, REFINEMENT)

    assert [entry["llm_calls"][0]["latency_ms"] for entry in refinement] == [1, 3]
    assert len(step_entries(history, ESTIMATION)) == 1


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
    assert markdown_table([("Latency", "6.38 s")]).endswith("| 6.38\u00a0s |")


def test_table_escapes_pipes():
    assert markdown_table([("Model", "a|b")]).endswith("| Model | a\\|b |")
