"""element_snapshots: deterministic DOM facts about the elements a fix may target."""

from __future__ import annotations

from typing import Any, cast

from playwright.async_api import Page

from janus.core.config import Settings
from janus.models.dom import ElementSnapshot
from janus.tools.dom_js import LABEL_TEXT_JS, SELECTOR_JS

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

_SNAPSHOT_JS = (
    "({ selectors, maxChars, contextChars, props, sourceChars }) => {"
    + SELECTOR_JS
    + LABEL_TEXT_JS
    + r"""
  // Visible, non-interactive text elements beside a form control (what a label should reuse).
  const labelSources = (el) => {
    if (!isControl(el)) return [];
    const out = [];
    for (const near of [el.previousElementSibling, el.nextElementSibling]) {
      if (!near || !isVisible(near) || near.matches(INTERACTIVE)) continue;
      if (near.matches('label') && near.control) continue;  // already labels a control
      if (near.querySelector(INTERACTIVE + ', img, svg, video, canvas, iframe')) continue;
      const text = norm(near.innerText || near.textContent || '');
      if (!text || text.length > sourceChars) continue;
      const selector = sel(near);
      let unique = false;
      try {
        unique = document.querySelectorAll(selector).length === 1;
      } catch (e) {
        unique = false;
      }
      if (!unique || near.outerHTML.length > maxChars) continue;
      out.push({ selector, text, outer_html: near.outerHTML });
    }
    return out;
  };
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
      context_text: parent && !container ? clip(norm(parent.innerText || ''), contextChars) : '',
      label_sources: container ? [] : labelSources(el),
      styles,
    };
  });
}
"""
)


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
                "sourceChars": settings.fix_label_source_chars,
            },
        ),
    )
    return [ElementSnapshot(page_index=page_index, **r) for r in raw]
