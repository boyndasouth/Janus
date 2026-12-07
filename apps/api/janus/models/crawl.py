"""Models for crawl discovery."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

SkipReason = Literal[
    "robots",
    "robots_unchecked",  # on a host past CRAWL_MAX_ROBOTS_ORIGINS: its robots.txt was not read
    "off_domain",
    "ssrf",
    "non_html",
    "duplicate",
    "over_limit",
]


class RobotsRule(BaseModel):
    model_config = ConfigDict(frozen=True)

    allow: bool
    pattern: str


class RobotsRules(BaseModel):
    """The rule group that applies to our user agent (RFC 9309)."""

    model_config = ConfigDict(frozen=True)

    robots_url: str
    status: Literal["ok", "missing", "unreachable"]
    """missing (4xx) = allow all; unreachable (5xx / network) = disallow all, per RFC 9309."""
    rules: list[RobotsRule]
    sitemaps: list[str]


class CrawlCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    source: Literal["start", "link", "sitemap"]
    pattern: str
    """Template guess from the URL path, e.g. /blog/{*} or /item/{id}."""


class SkippedUrl(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    reason: SkipReason


class CrawlResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_url: str
    final_url: str
    """Start URL after validated redirects."""
    registrable_domain: str
    robots: RobotsRules
    page_budget: int
    selected: list[CrawlCandidate]
    """Deterministic pick: start page + one URL per template pattern, up to the budget.
    Also the fallback plan when no LLM is available."""
    candidates: list[CrawlCandidate]
    skipped: list[SkippedUrl]
