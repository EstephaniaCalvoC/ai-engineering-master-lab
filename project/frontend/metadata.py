"""The metadata of the estimates, as the side panel shows it. No Streamlit code, so it can
be tested alone.

A history entry is one estimate the user got: {"step": ..., "source": ..., "model": ...,
"provider": ..., "prompt_version": ..., "llm_calls": [...]}. A cache hit has no calls, so
its list is empty. An estimate has more than one call when the main provider failed and
the fallback answered. Estimates that fail completely are not recorded, so the totals can
be lower than the real cost.

The values come from the backend. None means unknown, and is never shown as zero, except
for a cache hit, which made no calls at all.
"""

ESTIMATION = "estimation"
# In the order the panel shows them
STEPS = ((ESTIMATION, "Estimation step"),)
UNKNOWN = "—"
# The labels of the backend's `source` values (api_client.SOURCES)
SOURCE_LABELS = {"llm": "LLM", "cache": "Cache", "semantic_cache": "Similar cache"}
# Values up to this length stay on one line in the narrow sidebar
MAX_UNBROKEN_CHARS = 12
NO_BREAK_SPACE = " "


def history_entry(response: dict) -> dict | None:
    """The entry for one estimate reply, or None when the reply has no known source."""
    source = response.get("source")
    if source not in SOURCE_LABELS:
        return None
    raw_calls = response.get("llm_calls")
    calls = (
        [call for call in raw_calls if isinstance(call, dict)]
        if isinstance(raw_calls, list)
        else []
    )
    return {
        "step": ESTIMATION,
        "source": source,
        "model": response.get("model"),
        "provider": response.get("provider"),
        "prompt_version": response.get("system_prompt_version"),
        "llm_calls": calls,
    }


def step_entries(history: list[dict], step: str) -> list[dict]:
    return [entry for entry in history if entry["step"] == step]


def format_source(value) -> str:
    return SOURCE_LABELS.get(value, UNKNOWN)


def format_text(value) -> str:
    return UNKNOWN if value is None or value == "" else str(value)


def format_count(value) -> str:
    return UNKNOWN if value is None else f"{value:,}"


def format_ms(value) -> str:
    if value is None:
        return UNKNOWN
    return f"{value:,} ms" if value < 1000 else f"{value / 1000:.2f} s"


def format_cost(value) -> str:
    # Six decimals: one call can cost much less than a cent
    return UNKNOWN if value is None else f"${value:,.6f}"


def format_flag(value) -> str:
    return UNKNOWN if value is None else ("Yes" if value else "No")


# (title, ((label, field, formatter), ...))
SECTIONS = (
    (
        "Performance",
        (
            ("Latency", "latency_ms", format_ms),
            ("Time to first token", "time_to_first_token_ms", format_ms),
            ("Retries", "retry_count", format_count),
            ("Fallback used", "fallback_used", format_flag),
        ),
    ),
    (
        "Tokens and cache",
        (
            ("Input (not cached)", "tokens_in", format_count),
            ("Cache read", "tokens_cache_read", format_count),
            ("Cache write", "tokens_cache_write", format_count),
            ("Output", "tokens_out", format_count),
            ("Cache hit", "cache_hit", format_flag),
        ),
    ),
    (
        "Cost (USD)",
        (
            ("Input", "cost_input_usd", format_cost),
            ("Cache read", "cost_cache_read_usd", format_cost),
            ("Cache write", "cost_cache_write_usd", format_cost),
            ("Output", "cost_output_usd", format_cost),
            ("Total", "cost_usd", format_cost),
        ),
    ),
    (
        "Request",
        (
            ("Operation", "operation", format_text),
            ("Prompt version", "prompt_version", format_text),
            ("Request ID", "request_id", format_text),
        ),
    ),
)

# Shown only when the call has them
ERROR_FIELDS = (("Error", "error_type"), ("HTTP status", "http_status"))

TOTAL_FIELDS = (
    ("Time in LLM calls", "latency_ms", format_ms),
    ("Input tokens (not cached)", "tokens_in", format_count),
    ("Cache read tokens", "tokens_cache_read", format_count),
    ("Cache write tokens", "tokens_cache_write", format_count),
    ("Output tokens", "tokens_out", format_count),
    ("Cost (USD)", "cost_usd", format_cost),
)


def attempt_title(call: dict) -> str:
    title = (
        f"{format_text(call.get('provider'))} / {format_text(call.get('model'))} · "
        f"{format_text(call.get('outcome'))}"
    )
    return f"{title} · fallback" if call.get("fallback_used") else title


def call_sections(call: dict) -> list[tuple[str, list[tuple[str, str]]]]:
    """The details of one call, as (section title, [(label, value)])."""
    sections = [
        (title, [(label, show(call.get(key))) for label, key, show in fields])
        for title, fields in SECTIONS
    ]
    errors = [
        (label, str(call[key]))
        for label, key in ERROR_FIELDS
        if call.get(key) is not None
    ]
    return [("Error", errors), *sections] if errors else sections


def totals(entries: list[dict]) -> list[tuple[str, str]]:
    """The totals over every call of the entries, as (label, value).

    A total adds the known values and says how many calls it leaves out, so a partial
    total never looks complete. With no calls at all (only cache hits), every total is
    zero: nothing was called, so nothing is unknown.
    """
    calls = [call for entry in entries for call in entry["llm_calls"]]
    if not calls:
        return [("LLM calls", format_count(0))] + [
            (label, show(0)) for label, _, show in TOTAL_FIELDS
        ]
    rows = [("LLM calls", format_count(len(calls)))]
    for label, key, show in TOTAL_FIELDS:
        known = [call[key] for call in calls if call.get(key) is not None]
        value = show(sum(known) if known else None)
        missing = len(calls) - len(known)
        if known and missing:
            value += f" (+ {missing} unknown)"
        rows.append((label, value))
    return rows


def markdown_table(rows: list[tuple[str, str]]) -> str:
    lines = ["| Field | Value |", "|---|---|"]
    for label, value in rows:
        if len(value) <= MAX_UNBROKEN_CHARS:
            value = value.replace(" ", NO_BREAK_SPACE)
        # A pipe would split the cell
        value = value.replace("|", "\\|")
        lines.append(f"| {label} | {value} |")
    return "\n".join(lines)
