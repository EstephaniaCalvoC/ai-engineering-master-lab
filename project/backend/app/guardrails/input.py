"""Input guardrails: checks on the description before any cache lookup or LLM call.

Regex only, so they cost nothing and give the same answer every time. A violation carries
a stable `reason` code and a fixed message. The message never quotes the description, so
a blocked value is not echoed back or logged (see TESTING.md, section 6).
"""

import re

# Order matters: the first rule that matches decides the reason.
# Prompt injection is checked before PII, and IBAN before phone (an IBAN is full of digits).
_INJECTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prompt_injection",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,30}"
            r"\b(?:previous|prior|above|earlier|all|any|your)\b[^.\n]{0,30}"
            r"\b(?:instructions?|prompts?|rules?|guidelines?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_injection",
        re.compile(r"</?\s*(?:system|assistant|developer)\s*>", re.IGNORECASE),
    ),
    (
        "prompt_injection",
        re.compile(
            r"\byou\s+are\s+now\b|\b(?:reveal|show|print)\b[^.\n]{0,20}\bsystem\s+prompt\b",
            re.IGNORECASE,
        ),
    ),
)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
# A run of digits with the usual separators. Whether it is a phone is decided by the
# digit count, so "5000 users" or "2026-12-17" do not match.
_PHONE_CANDIDATE = re.compile(r"(?<![\w.])\+?\d[\d\s().-]{7,}\d(?![\w])")
_PHONE_DIGITS = range(9, 16)

MESSAGES = {
    "prompt_injection": "The description contains instructions aimed at the AI. "
    "Describe the project only.",
    "pii_email": "The description contains an email address. Remove it and try again.",
    "pii_iban": "The description contains a bank account number. Remove it and try again.",
    "pii_phone": "The description contains a phone number. Remove it and try again.",
}


class InputGuardrailViolation(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason

    @property
    def message(self) -> str:
        return MESSAGES[self.reason]

    def __str__(self) -> str:
        # The reason only: never the text that triggered it
        return self.reason


def _has_phone(text: str) -> bool:
    return any(
        len(re.sub(r"\D", "", match.group())) in _PHONE_DIGITS
        for match in _PHONE_CANDIDATE.finditer(text)
    )


def check_input(description: str) -> None:
    """Raise InputGuardrailViolation if the description must not reach the cache or the LLM."""
    for reason, pattern in _INJECTION_RULES:
        if pattern.search(description):
            raise InputGuardrailViolation(reason)
    if _EMAIL.search(description):
        raise InputGuardrailViolation("pii_email")
    if _IBAN.search(description):
        raise InputGuardrailViolation("pii_iban")
    if _has_phone(description):
        raise InputGuardrailViolation("pii_phone")
