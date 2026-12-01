"""RFC 9309 robots.txt parsing and matching (pure, no network)."""

from __future__ import annotations

import pytest

from curbcut.models.crawl import RobotsRules
from curbcut.tools.robots import is_allowed, parse_robots, product_token

UA = "CurbCutBot/0.1 (+https://curbcut.example/bot)"


def _rules(text: str, ua: str = UA) -> RobotsRules:
    rules, sitemaps = parse_robots(text, ua)
    return RobotsRules(
        robots_url="https://x.test/robots.txt", status="ok", rules=rules, sitemaps=sitemaps
    )


def test_product_token() -> None:
    assert product_token(UA) == "curbcutbot"


ROBOTS = """
User-agent: *
Disallow: /private/
Allow: /private/ok.html
Disallow: /*?sort=
Disallow: /*.php$

User-agent: bot
Disallow: /
"""


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/", True),
        ("/about", True),
        ("/private/x.html", False),
        ("/private/ok.html", True),  # longer Allow wins
        ("/shop?sort=price", False),  # wildcard
        ("/shop?page=2", True),
        ("/index.php", False),  # $ anchor
        ("/index.php?x=1", True),  # $ anchor: query makes it not match
    ],
)
def test_wildcards_anchors_and_longest_match(path: str, allowed: bool) -> None:
    # 'User-agent: bot' must NOT apply to curbcutbot (exact token match, not substring).
    assert is_allowed(_rules(ROBOTS), f"https://x.test{path}") is allowed


def test_specific_group_beats_star() -> None:
    text = "User-agent: *\nDisallow: /\n\nUser-agent: CurbCutBot\nDisallow: /admin\n"
    robots = _rules(text)
    assert is_allowed(robots, "https://x.test/page")
    assert not is_allowed(robots, "https://x.test/admin/users")


def test_grouped_user_agents_and_comments() -> None:
    text = "User-agent: foo\nUser-agent: curbcutbot  # us\nDisallow: /tmp  # temp\n"
    assert not is_allowed(_rules(text), "https://x.test/tmp/a")


def test_empty_disallow_allows_everything_and_tie_goes_to_allow() -> None:
    assert is_allowed(_rules("User-agent: *\nDisallow:\n"), "https://x.test/a")
    tie = "User-agent: *\nDisallow: /a\nAllow: /a\n"
    assert is_allowed(_rules(tie), "https://x.test/a")


def test_sitemaps_collected() -> None:
    _, sitemaps = parse_robots("Sitemap: https://x.test/s1.xml\nSitemap: /s2.xml\n", UA)
    assert sitemaps == ["https://x.test/s1.xml", "/s2.xml"]


def test_unreachable_means_disallow_all_and_missing_means_allow_all() -> None:
    url = "https://x.test/robots.txt"
    unreachable = RobotsRules(robots_url=url, status="unreachable", rules=[], sitemaps=[])
    missing = RobotsRules(robots_url=url, status="missing", rules=[], sitemaps=[])
    assert not is_allowed(unreachable, "https://x.test/")
    assert is_allowed(missing, "https://x.test/")
