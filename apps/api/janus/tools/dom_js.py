"""JavaScript snippets shared by the browser tools (prepended inside `page.evaluate` bodies)."""

from __future__ import annotations

# `sel(el)`: a short, unique-enough CSS selector. A unique #id wins; otherwise an nth-of-type
# path up to the nearest unique id (or html). Shadow-DOM selectors are not unique across roots.
# Sibling positions and id lookups are cached for the duration of one `page.evaluate` call
# (the snippet is prepended inside each body), so selecting every element of a huge table is
# linear, not quadratic; the selectors are the same as without the cache. Code that keeps
# `sel` alive across DOM changes (an event listener) must call `resetSel()` first.
SELECTOR_JS = r"""
const __idUnique = new Map();
let __siblings = new WeakMap();
const resetSel = () => { __idUnique.clear(); __siblings = new WeakMap(); };
const uniqueId = (el) => {
  if (!el.id) return false;
  if (!__idUnique.has(el.id)) {
    __idUnique.set(el.id, document.querySelectorAll('#' + CSS.escape(el.id)).length === 1);
  }
  return __idUnique.get(el.id);
};
const siblingInfo = (parent) => {
  let info = __siblings.get(parent);
  if (!info) {
    const counts = new Map();
    const index = new Map();
    for (const c of parent.children) {
      const n = (counts.get(c.tagName) || 0) + 1;
      counts.set(c.tagName, n);
      index.set(c, n);
    }
    info = { counts, index };
    __siblings.set(parent, info);
  }
  return info;
};
const sel = (el) => {
  if (uniqueId(el)) return '#' + CSS.escape(el.id);
  const parts = [];
  let node = el;
  while (node && node.nodeType === 1 && node !== document.documentElement) {
    if (uniqueId(node)) { parts.unshift('#' + CSS.escape(node.id)); return parts.join(' > '); }
    const tag = node.tagName.toLowerCase();
    const parent = node.parentElement;
    if (!parent) { parts.unshift(tag); break; }
    const { counts, index } = siblingInfo(parent);
    parts.unshift(
      counts.get(node.tagName) > 1 ? `${tag}:nth-of-type(${index.get(node)})` : tag
    );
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
