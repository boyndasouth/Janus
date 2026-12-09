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
    "({ selectors, maxChars, contextChars, props, sourceChars, maxRules }) => {"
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
  // Page rules that set the element's colour / focus styles (a shorthand, else its longhands).
  const RULE_PROPS = [
    ['color'], ['background-color'],
    ['outline', 'outline-style', 'outline-width', 'outline-color'], ['box-shadow'],
  ];
  const STATE = /:(?:focus-visible|focus-within|focus|hover|active)\b/g;
  const selectorParts = (text) => {  // a selector list split on top-level commas
    const out = [];
    let depth = 0;
    let cur = '';
    for (const ch of text) {
      if (ch === '(' || ch === '[') depth++;
      else if (ch === ')' || ch === ']') depth--;
      if (ch === ',' && depth === 0) { out.push(cur.trim()); cur = ''; } else cur += ch;
    }
    if (cur.trim()) out.push(cur.trim());
    return out;
  };
  const matchesSelector = (el, s) => {  // a :focus / :hover rule counts as matching
    try {
      if (el.matches(s)) return true;
      const bare = s.replace(STATE, '').trim();
      return bare !== s && bare !== '' && el.matches(bare);
    } catch (e) {
      return false;
    }
  };
  // (ids, classes / attributes / pseudo-classes, types) as one number; :is/:not args count
  const specificity = (s) => {
    const t = s.replace(/"[^"]*"|'[^']*'/g, '');
    const ids = (t.match(/#[\w-]+/g) || []).length;
    const classRx = /\.[\w-]+|\[[^\]]*\]|(?<!:):(?!not\(|is\(|where\()[\w-]+/g;
    const classes = (t.match(classRx) || []).length;
    const types = (t.replace(/[#.][\w-]+|\[[^\]]*\]|::?[\w-]+/g, ' ')
      .match(/(?:^|[\s>+~(])[a-zA-Z][\w-]*/g) || []).length + (t.match(/::[\w-]+/g) || []).length;
    return ids * 10000 + classes * 100 + types;
  };
  // For each style, the page rule that wins on this element; listed only when it beats a rule
  // on the element's own selector (else a fix on that selector already applies).
  const styleRules = (el, own) => {
    const best = new Map();  // style group -> { selector, rank, declarations }
    let order = 0;
    const visit = (rules) => {
      for (const rule of rules) {
        if (rule.media && rule.cssRules) {
          if (matchMedia(rule.media.mediaText).matches) visit(rule.cssRules);
          continue;
        }
        if (!rule.selectorText || !rule.style) continue;
        order++;
        const mine = selectorParts(rule.selectorText).filter((s) => matchesSelector(el, s));
        if (!mine.length) continue;
        const selector = mine.reduce((a, b) => (specificity(b) > specificity(a) ? b : a));
        RULE_PROPS.forEach(([short, ...longs], group) => {
          const props = rule.style.getPropertyValue(short) ? [short] : longs;
          const decl = props.filter((p) => rule.style.getPropertyValue(p)).map((p) =>
            `${p}: ${rule.style.getPropertyValue(p)}` +
            (rule.style.getPropertyPriority(p) ? ' !important' : ''));
          if (!decl.length) return;
          const important = props.some((p) => rule.style.getPropertyPriority(p));
          const rank = [important ? 1 : 0, specificity(selector), order];
          const prev = best.get(group);
          const wins = !prev || rank[0] !== prev.rank[0] ? !prev || rank[0] > prev.rank[0]
            : rank[1] !== prev.rank[1] ? rank[1] > prev.rank[1] : true;
          if (wins) best.set(group, { selector, rank, declarations: decl.join('; ') });
        });
      }
    };
    for (const sheet of document.styleSheets) {
      let rules;
      try { rules = sheet.cssRules; } catch (e) { continue; }  // cross-origin sheet
      visit(rules);
    }
    const ownRank = specificity(own);
    const found = new Map();
    for (const w of best.values()) {
      if (w.selector === own || (!w.rank[0] && w.rank[1] <= ownRank)) continue;
      const prev = found.get(w.selector);
      found.set(w.selector, prev ? `${prev}; ${w.declarations}` : w.declarations);
    }
    const out = [...found].map(([selector, declarations]) => ({ selector, declarations }));
    return maxRules > 0 ? out.slice(0, maxRules) : [];
  };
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
      style_rules: container ? [] : styleRules(el, selector),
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
                "maxRules": settings.fix_max_style_rules,
            },
        ),
    )
    return [ElementSnapshot(page_index=page_index, **r) for r in raw]
