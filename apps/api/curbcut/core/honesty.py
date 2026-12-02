"""Honesty rules for everything a report says (SPEC §6 agent 10, CLAUDE.md rule 9).

Enforced by code, not only by the Honesty Critic:
- banned phrases ("compliant", "fully accessible", "ADA certified") are matched as substrings,
  case- and spacing/hyphen-insensitive, so "non-compliant" and "ADA-certified" are caught too
- every number in AI-written text must come from the scan data (`unsupported_numbers`)
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from typing import Any, cast

from curbcut.core.config import Settings

DEFAULT_BANNED: tuple[str, ...] = tuple(
    cast(list[str], Settings.model_fields["honesty_banned_phrases"].default)
)


class HonestyError(Exception):
    """A report (including code-written text) contains a banned phrase. Always a bug."""


@lru_cache(maxsize=8)
def _pattern(phrases: tuple[str, ...]) -> re.Pattern[str]:
    parts = [
        r"[\s\-_]*".join(re.escape(word) for word in re.split(r"[\s\-_]+", p.strip()) if word)
        for p in phrases
        if p.strip()
    ]
    return re.compile("|".join(parts) or r"(?!x)x", re.IGNORECASE)


# Identifiers supplied by the site, not claims: page URLs and CSS id selectors. A page at
# https://example.com/ada-compliant-guide or an element #ada-compliant-form must not trip the
# gate; the prose around them is still checked.
_IDENTIFIER = re.compile(r"https?://[^\s)\]>\"']+|(?<![\w&])#[A-Za-z][\w:.-]*")


def without_identifiers(text: str) -> str:
    return _IDENTIFIER.sub(" ", text)


def find_banned(text: str, phrases: Sequence[str] = DEFAULT_BANNED) -> list[str]:
    """Banned phrases in prose (identifiers such as URLs and #selectors are skipped)."""
    return [m.group(0) for m in _pattern(tuple(phrases)).finditer(without_identifiers(text))]


IDENTIFIER_FIELDS = frozenset(
    {
        "url",
        "pages",
        "pages_audited",
        "refs",
        "evidence",
        "fix_id",
        "cluster_id",
        "id",
        "selector",
        "selectors",
        "wcag_sc",
    }  # fmt: skip
)
"""Report fields that hold identifiers (URLs, selectors, ids, file paths), never prose."""


def strings_in(value: Any, skip: frozenset[str] = frozenset()) -> list[str]:
    """Every string inside a (dumped) model: dict values, lists, nested; keys in `skip` are
    left out."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        items = cast(Mapping[Any, Any], value).items()
        return [s for k, v in items if k not in skip for s in strings_in(v, skip)]
    if isinstance(value, list | tuple | set):
        return [s for v in cast(Iterable[Any], value) for s in strings_in(v, skip)]
    return []


def assert_honest(texts: Iterable[str], phrases: Sequence[str] = DEFAULT_BANNED) -> None:
    pattern = _pattern(tuple(phrases))
    in_word = re.compile(rf"\S*(?:{pattern.pattern})\S*", re.IGNORECASE)
    hits = sorted({m.group(0) for t in texts for m in in_word.finditer(without_identifiers(t))})
    if hits:
        raise HonestyError(f"report contains banned phrases: {hits}")


def neutralize(text: str, phrases: Sequence[str] = DEFAULT_BANNED) -> str:
    """For third-party text quoted in a report (axe help text, page content): replace a banned
    phrase so a quotation can't make the report overclaim. URLs and #selectors are kept."""
    pattern = _pattern(tuple(phrases))
    out: list[str] = []
    last = 0
    for m in _IDENTIFIER.finditer(text):
        out.append(pattern.sub("[wording removed]", text[last : m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(pattern.sub("[wording removed]", text[last:]))
    return "".join(out)


# ---- numbers ------------------------------------------------------------------------------

_WCAG_VERSION = re.compile(r"(?<![\d.])2\.[0-2](?!\d|\.\d)")
_SC_ID = re.compile(r"(?<![\d.])\d\.\d{1,2}\.\d{1,2}(?!\d|\.\d)")
_REFS = re.compile(
    r"https?://\S+"  # page URLs are scan data
    r"|\[[^\]]*\]"  # [c3], [axe:p0:label]
    r"|`[^`]*`"  # code spans
    r"|\b[a-z]+:p\d+:[\w:.-]+"  # evidence ids
    r"|\bc\d+(?:-a\d+)?\b"  # cluster / fix ids
    r"|\bh[1-6]\b"  # heading levels
    r"|#[\w-]+"  # selectors
    r"|\bp\d+\b",  # page refs
    re.IGNORECASE,
)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def number_tokens(text: str) -> list[str]:
    """Numbers in text, normalized ("1,200" -> "1200"), after removing WCAG versions, success
    criterion ids and finding/cluster ids, which are always allowed."""
    cleaned = _REFS.sub(" ", text)
    cleaned = _SC_ID.sub(" ", cleaned)
    cleaned = _WCAG_VERSION.sub(" ", cleaned)
    return [_normalize(m.group(0)) for m in _NUMBER.finditer(cleaned)]


def _normalize(token: str) -> str:
    token = token.replace(",", "")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token


def allowed_numbers(values: Iterable[object], texts: Iterable[str] = ()) -> set[str]:
    """Numbers the report may mention: computed values plus numbers in the scan data."""
    allowed = {_normalize(str(v)) for v in values if isinstance(v, int | float)}
    for text in texts:
        allowed |= {_normalize(m.group(0)) for m in _NUMBER.finditer(text)}
    return allowed


def unsupported_numbers(text: str, allowed: set[str]) -> list[str]:
    return [n for n in number_tokens(text) if n not in allowed]
