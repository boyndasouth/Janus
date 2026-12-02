"""element_snapshots: deterministic DOM facts about the elements a fix may target."""

from __future__ import annotations

from typing import Any, cast

from playwright.async_api import Page

from curbcut.core.config import Settings
from curbcut.models.dom import ElementSnapshot

STYLE_PROPS: tuple[str, ...] = (
    "color",
    "background-color",
    "font-size",
    "font-weight",
    "outline-style",
    "outline-width",
    "outline-color",
    "box-shadow",
)

_SNAPSHOT_JS = """
({ selectors, maxChars, contextChars, props }) => {
  const openTag = (el) => {
    const html = el.outerHTML;
    const end = html.indexOf('>');
    return end < 0 ? html : html.slice(0, end + 1);
  };
  const clip = (text, n) => (text.length <= n ? text : text.slice(0, n) + '…');
  return selectors.map((selector) => {
    let nodes;
    try {
      nodes = document.querySelectorAll(selector);
    } catch (e) {
      return { selector, matches: 0, error: String(e).slice(0, 200) };
    }
    if (nodes.length !== 1) return { selector, matches: nodes.length };
    const el = nodes[0];
    const html = el.outerHTML;
    const container = el === document.documentElement || el === document.body;
    const complete = !container && html.length <= maxChars;
    const parent = el.parentElement;
    const cs = getComputedStyle(el);
    const styles = {};
    for (const p of props) styles[p] = cs.getPropertyValue(p);
    return {
      selector,
      matches: 1,
      outer_html: complete ? html : openTag(el),
      complete,
      parent_tag: parent && !container ? openTag(parent) : '',
      context_text: parent && !container
        ? clip((parent.innerText || '').replace(/\\s+/g, ' ').trim(), contextChars) : '',
      styles,
    };
  });
}
"""


async def element_snapshots(
    page: Page, page_index: int, selectors: list[str], *, settings: Settings
) -> list[ElementSnapshot]:
    """Snapshot each selector on a loaded page (deduplicated, in the given order)."""
    unique = list(dict.fromkeys(s for s in selectors if s))
    if not unique:
        return []
    raw = cast(
        list[dict[str, Any]],
        await page.evaluate(
            _SNAPSHOT_JS,
            {
                "selectors": unique,
                "maxChars": settings.fix_max_element_chars,
                "contextChars": settings.fix_context_chars,
                "props": list(STYLE_PROPS),
            },
        ),
    )
    return [ElementSnapshot(page_index=page_index, **r) for r in raw]
