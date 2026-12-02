"""Provider error text that is safe to store, emit and print.

Provider errors are kept in full (the first line alone is often just `geminiException - {`),
but they can echo request details: a Gemini URL carries `?key=...`, and some SDKs repeat
headers. Before an error leaves the LLM layer it goes through `clean_error`:
- every configured secret value (env vars ending in _API_KEY or containing SECRET) is replaced
- key-like patterns (Google, Groq, OpenRouter, OpenAI-style keys, Bearer tokens, `key=` query
  parameters, `api_key`/`Authorization` values, long opaque tokens with digits) are replaced
- whitespace is collapsed to single spaces and the text is capped at `limit` characters
"""

from __future__ import annotations

import os
import re

REDACTED = "[REDACTED]"

_WORD = r"[0-9A-Za-z_\-]"
_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"gsk_[0-9A-Za-z]{20,}"),
    re.compile(r"sk-or-[0-9A-Za-z\-]{20,}"),
    re.compile(r"\bsk-[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)(bearer\s+)[0-9A-Za-z._\-]{8,}"),
    re.compile(r"(?i)([?&](?:key|api_key|apikey|token)=)[^&\s\"'<>]+"),
    re.compile(
        r"(?i)((?:api[_-]?key|authorization|x-goog-api-key)[\"']?\s*[:=]\s*[\"']?)"
        r"(?:bearer\s+)?[^\s\"',}]+"
    ),
    # long opaque tokens; a digit and a letter are required so identifiers such as
    # GenerateRequestsPerDayPerProjectPerModel-FreeTier (the quota that was hit) survive
    re.compile(rf"(?<!{_WORD})(?={_WORD}*\d)(?={_WORD}*[A-Za-z]){_WORD}{{40,}}"),
]


def _secret_values() -> list[str]:
    return sorted(
        (
            value
            for name, value in os.environ.items()
            if value and len(value) >= 12 and (name.endswith("_API_KEY") or "SECRET" in name)
        ),
        key=len,
        reverse=True,
    )


def redact(text: str) -> str:
    for value in _secret_values():
        text = text.replace(value, REDACTED)
    for pattern in _PATTERNS:
        text = pattern.sub(
            lambda m: (m.group(1) if m.re.groups else "") + REDACTED,
            text,
        )
    return text


def clean_error(error: BaseException | str, limit: int = 1000) -> str:
    """`Type: message` (or the string), redacted, on one line, at most `limit` characters."""
    text = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
    text = " ".join(redact(text).split())
    if len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text
