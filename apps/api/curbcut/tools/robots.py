"""robots_check: fetch and evaluate robots.txt per RFC 9309.

Implemented here (not urllib.robotparser) because the stdlib parser has no `*` / `$` wildcard
support, which would make us ignore common rules like `Disallow: /*?sort=`.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

import httpx

from curbcut.core.config import Settings
from curbcut.core.ssrf import Resolver, UrlRejectedError, safe_get, system_resolver
from curbcut.models.crawl import RobotsRule, RobotsRules

_MAX_ROBOTS_BYTES = 500_000  # RFC 9309 requires parsing at least 500 KiB


def product_token(user_agent: str) -> str:
    """'CurbCutBot/0.1 (+https://…)' -> 'curbcutbot'."""
    return re.split(r"[/\s]", user_agent.strip(), maxsplit=1)[0].lower()


def parse_robots(text: str, user_agent: str) -> tuple[list[RobotsRule], list[str]]:
    """Return (rules for our agent, sitemap URLs). Groups for our token win over '*'."""
    token = product_token(user_agent)
    groups: list[tuple[list[str], list[RobotsRule]]] = []
    sitemaps: list[str] = []
    agents: list[str] = []
    rules: list[RobotsRule] = []
    last_was_agent = False

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        field, _, value = line.partition(":")
        field = field.strip().lower()
        value = value.strip()
        if field == "user-agent":
            if not last_was_agent and (agents or rules):
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
            last_was_agent = True
            continue
        if field == "sitemap":
            if value:
                sitemaps.append(value)
            continue
        last_was_agent = False
        if field in ("allow", "disallow") and agents:
            if field == "disallow" and not value:
                continue  # empty Disallow = allow everything
            rules.append(RobotsRule(allow=field == "allow", pattern=value))
    if agents or rules:
        groups.append((agents, rules))

    # RFC 9309: match our product token exactly (case-insensitive); fall back to '*'.
    specific = [r for a, rs in groups if token in a for r in rs]
    if any(token in a for a, _ in groups):
        return specific, sitemaps
    return [r for a, rs in groups if "*" in a for r in rs], sitemaps


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(regex + ("$" if anchored else ""))


def is_allowed(robots: RobotsRules, url: str) -> bool:
    if robots.status == "unreachable":
        return False
    parts = urlsplit(url)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    best: RobotsRule | None = None
    best_len = -1
    for rule in robots.rules:
        if _pattern_regex(rule.pattern).match(path):
            length = len(rule.pattern)
            if length > best_len or (length == best_len and rule.allow):
                best, best_len = rule, length
    return best is None or best.allow


async def robots_check(
    url: str,
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    resolver: Resolver = system_resolver,
) -> RobotsRules:
    parts = urlsplit(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        response = await safe_get(
            robots_url,
            client=client,
            settings=settings,
            resolver=resolver,
            max_bytes=_MAX_ROBOTS_BYTES,
        )
    except (UrlRejectedError, httpx.HTTPError):
        return RobotsRules(robots_url=robots_url, status="unreachable", rules=[], sitemaps=[])
    if 400 <= response.status_code < 500:
        return RobotsRules(robots_url=robots_url, status="missing", rules=[], sitemaps=[])
    if response.status_code >= 500:
        return RobotsRules(robots_url=robots_url, status="unreachable", rules=[], sitemaps=[])
    text = response.body.decode("utf-8", errors="replace")
    rules, sitemaps = parse_robots(text, settings.user_agent)
    return RobotsRules(
        robots_url=robots_url,
        status="ok",
        rules=rules,
        sitemaps=[urljoin(robots_url, s) for s in sitemaps],
    )
