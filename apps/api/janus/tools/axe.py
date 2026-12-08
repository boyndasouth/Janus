"""run_axe: inject the vendored axe-core into a page and return typed results."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, cast

from playwright.async_api import Browser, Page

from janus.core.config import Settings
from janus.models.axe import AxeFinding, AxeNode, AxeResult
from janus.tools.browser import open_page

_WCAG_TAG = re.compile(r"^wcag(\d)(\d)(\d+)$")

COVERAGE_RULES = frozenset({"frame-tested"})
"""Rules where axe reports on its own coverage, not on the page ("frames should be tested with
axe-core": Janus runs axe in the main document only). Not findings; content inside iframes is
a documented limitation."""

_RUN_AXE_JS = """
async ({ tags, include }) => {
  const flat = (t) => (Array.isArray(t) ? t.join(' >>> ') : String(t));
  const shape = (r) => ({
    id: r.id, impact: r.impact ?? null, tags: r.tags, help: r.help, helpUrl: r.helpUrl,
    nodes: r.nodes.map((n) => ({
      target: n.target.map(flat), html: n.html, failureSummary: n.failureSummary ?? null,
    })),
  });
  const context = include && include.length ? { include: include.map((s) => [s]) } : document;
  const r = await window.axe.run(context, {
    runOnly: { type: 'tag', values: tags },
    resultTypes: ['violations', 'incomplete'],
  });
  return {
    version: window.axe.version,
    violations: r.violations.map(shape),
    incomplete: r.incomplete.map(shape),
    passes: r.passes.length,
    inapplicable: r.inapplicable.length,
  };
}
"""


def wcag_sc_from_tags(tags: list[str]) -> list[str]:
    """Map axe tags like 'wcag143' / 'wcag1410' to success criteria '1.4.3' / '1.4.10'."""
    found: set[str] = set()
    for tag in tags:
        match = _WCAG_TAG.match(tag)
        if match:
            found.add(".".join(match.groups()))
    return sorted(found, key=lambda sc: tuple(int(p) for p in sc.split(".")))


def _finding(raw: dict[str, Any]) -> AxeFinding:
    tags = [str(t) for t in raw["tags"]]
    sc = wcag_sc_from_tags(tags)
    return AxeFinding(
        rule_id=raw["id"],
        impact=raw["impact"],
        wcag_sc=sc,
        tags=tags,
        best_practice="best-practice" in tags and not sc,
        help=raw["help"],
        help_url=raw["helpUrl"],
        nodes=[
            AxeNode(target=n["target"], html=n["html"], failure_summary=n["failureSummary"])
            for n in raw["nodes"]
        ],
    )


async def run_axe(page: Page, *, settings: Settings, include: list[str] | None = None) -> AxeResult:
    """Run axe on a loaded page. `include` scopes the run to selectors (for the Verifier)."""
    has_axe = await page.evaluate("() => typeof window.axe !== 'undefined'")
    if not has_axe:
        await page.add_script_tag(path=settings.axe_path)
    tags = list(settings.axe_tags)
    if settings.axe_include_best_practice:
        tags.append("best-practice")
    raw = cast(
        dict[str, Any],
        await page.evaluate(_RUN_AXE_JS, {"tags": tags, "include": include or []}),
    )
    return AxeResult(
        url=page.url,
        axe_version=raw["version"],
        violations=[_finding(v) for v in raw["violations"]],
        incomplete=[_finding(v) for v in raw["incomplete"] if v["id"] not in COVERAGE_RULES],
        passes_count=raw["passes"],
        inapplicable_count=raw["inapplicable"],
        ran_at=datetime.now(UTC),
    )


async def run_axe_url(url: str, *, browser: Browser, settings: Settings) -> AxeResult:
    """Convenience wrapper: validate + load `url` in a hardened page, then run axe."""
    async with open_page(url, browser=browser, settings=settings) as session:
        return await run_axe(session.page, settings=settings)
