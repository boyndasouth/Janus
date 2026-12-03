"""JavaScript snippets shared by the browser tools (prepended inside `page.evaluate` bodies)."""

from __future__ import annotations

# `sel(el)`: a short, unique-enough CSS selector. A unique #id wins; otherwise an nth-of-type
# path up to the nearest unique id (or html). Shadow-DOM selectors are not unique across roots.
SELECTOR_JS = r"""
const uniqueId = (el) => el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1;
const sel = (el) => {
  if (uniqueId(el)) return '#' + CSS.escape(el.id);
  const parts = [];
  let node = el;
  while (node && node.nodeType === 1 && node !== document.documentElement) {
    if (uniqueId(node)) { parts.unshift('#' + CSS.escape(node.id)); return parts.join(' > '); }
    const tag = node.tagName.toLowerCase();
    const parent = node.parentElement;
    if (!parent) { parts.unshift(tag); break; }
    const same = [...parent.children].filter((c) => c.tagName === node.tagName);
    parts.unshift(same.length > 1 ? `${tag}:nth-of-type(${same.indexOf(node) + 1})` : tag);
    node = parent;
  }
  return ['html', ...parts].join(' > ');
};
"""

# Form controls and label text (snapshot label sources, Verifier duplicate-label check).
# `norm` collapses whitespace; `labelKey` also lower-cases and drops a trailing ":" or "*",
# so "Topic:" and "topic" count as the same visible text.
LABEL_TEXT_JS = r"""
const INTERACTIVE = 'a[href], button, input, select, textarea, summary, '
  + '[contenteditable=""], [contenteditable="true"], [tabindex]:not([tabindex="-1"])';
const CONTROL = 'select, textarea, input:not([type=hidden]):not([type=submit]):not([type=reset])'
  + ':not([type=button]):not([type=image])';
const isControl = (el) => el.nodeType === 1 && el.matches(CONTROL);
const norm = (text) => text.replace(/\s+/g, ' ').trim();
const labelKey = (text) => norm(text).toLowerCase().replace(/[\s:*]+$/, '');
const isVisible = (el) => {
  if (!el.getClientRects().length) return false;
  const cs = getComputedStyle(el);
  return cs.visibility !== 'hidden' && cs.visibility !== 'collapse' && cs.opacity !== '0';
};
"""
