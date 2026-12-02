"""Provider error text is redacted and capped before it is stored, emitted or printed."""

from __future__ import annotations

import pytest

from curbcut.llm.quota import QuotaWatcher
from curbcut.llm.redact import REDACTED, clean_error, redact

GOOGLE = "AIza" + "S" * 35
GEMINI_429 = (
    "litellm.RateLimitError: RateLimitError: geminiException - {\n"
    '  "error": {\n'
    '    "code": 429,\n'
    '    "message": "You exceeded your current quota. Quota exceeded for metric: '
    "generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 250, "
    'model: gemini-3.8-flash. quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier",\n'
    '    "status": "RESOURCE_EXHAUSTED"\n'
    "  }\n"
    "}\n"
    f"POST https://generativelanguage.googleapis.com/v1beta/models/x:generateContent?key={GOOGLE}"
)


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        (f"Authorization: Bearer {'t' * 30}", "Authorization: "),
        ('{"api_key": "abcdefghijkl123"}', '{"api_key": "'),
        ("url ?key=short123&alt=sse", "url ?key="),
        ("groq gsk_" + "a" * 30, "groq "),
        ("or sk-or-v1-" + "b" * 40, "or "),
        ("opaque " + "Z9" * 24, "opaque "),
    ],
)
def test_key_like_strings_are_redacted(raw: str, kept: str) -> None:
    out = redact(raw)
    assert REDACTED in out and out.startswith(kept)
    assert "t" * 30 not in out and "abcdefghijkl123" not in out and "short123" not in out


def test_configured_secret_values_are_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "plain-looking-secret-42")
    assert redact("echo plain-looking-secret-42 back") == f"echo {REDACTED} back"


def test_full_gemini_quota_error_is_kept_redacted_on_one_line() -> None:
    text = clean_error(GEMINI_429)
    assert "\n" not in text
    assert "GenerateRequestsPerDayPerProjectPerModel-FreeTier" in text  # the limit is named
    assert '"status": "RESOURCE_EXHAUSTED"' in text
    assert GOOGLE not in text and "?key=[REDACTED]" in text


def test_clean_error_caps_length() -> None:
    text = clean_error("x " * 2_000, limit=1_000)
    assert len(text) == 1_000 and text.endswith("…")


def test_watcher_keeps_full_redacted_message() -> None:
    watcher = QuotaWatcher()
    watcher.record("gemini/m", GEMINI_429)
    message = watcher.exhausted()["gemini"].message
    assert "geminiException - {" in message and "PerDay" in message and GOOGLE not in message


def test_long_identifiers_without_digits_survive() -> None:
    assert redact("GenerateRequestsPerDayPerProjectPerModel-FreeTier") == (
        "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    )
