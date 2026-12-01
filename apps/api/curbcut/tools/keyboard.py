"""keyboard_walk: Tab through a page and record focus order, visibility, traps, unreachable items.

Known limits (reported to agents, never hidden): listeners added with addEventListener on
non-focusable elements are only caught via cursor/role/onclick heuristics; shadow-DOM selectors
are not unique across shadow roots.
"""

from __future__ import annotations

import io
from typing import Any, cast

from PIL import Image, ImageChops
from playwright.async_api import FloatRect, Page

from curbcut.core.config import Settings
from curbcut.models.keyboard import (
    KEYBOARD_SC,
    BBox,
    FocusStop,
    KeyboardIssue,
    KeyboardWalkResult,
)

_PAD = 8
_PIXEL_DELTA = 16  # per-pixel luminance change that counts as "changed"

_HELPERS = r"""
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
const nameOf = (el) => {
  const byIds = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
    .map((id) => (id && document.getElementById(id)?.textContent) || '').join(' ');
  const label = el.labels && el.labels.length ? el.labels[0].textContent : '';
  const attr = (n) => el.getAttribute(n);
  return (attr('aria-label') || byIds.trim() || label || el.innerText ||
          attr('alt') || attr('title') || attr('placeholder') || '')
    .replace(/\s+/g, ' ').trim().slice(0, 80);
};
const describe = (el) => {
  const r = el.getBoundingClientRect();
  return {
    selector: sel(el), tag: el.tagName.toLowerCase(), role: el.getAttribute('role'),
    name: nameOf(el), bbox: { x: r.x, y: r.y, width: r.width, height: r.height },
  };
};
const deepActive = () => {
  let a = document.activeElement;
  while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
  return a;
};
"""

_ACTIVE_JS = (
    "() => {"
    + _HELPERS
    + """
  const a = deepActive();
  if (!a || a === document.body || a === document.documentElement) return null;
  return describe(a);
}"""
)

_STATIC_JS = (
    "() => {"
    + _HELPERS
    + """
  const NATIVE = 'a[href],area[href],button,input:not([type=hidden]),select,textarea,summary,' +
                 'iframe,[contenteditable=""],[contenteditable=true]';
  const ROLES = new Set(['button', 'link', 'checkbox', 'radio', 'switch', 'tab', 'menuitem',
                         'option', 'slider', 'combobox', 'textbox']);
  const isNative = (el) => el.matches(NATIVE) || (el.hasAttribute('tabindex') && el.tabIndex >= 0);
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none';
  };
  const candidates = [];
  const positive = [];
  for (const el of document.querySelectorAll('body *')) {
    if (!visible(el) || el.disabled || el.closest('[inert],[aria-hidden="true"]')) continue;
    if (el.tabIndex > 0) positive.push(describe(el));
    if (el.tagName === 'LABEL') continue;
    const native = isNative(el);
    const role = el.getAttribute('role');
    let reason = null;
    if (el.hasAttribute('onclick')) reason = 'onclick';
    else if (role && ROLES.has(role)) reason = 'role=' + role;
    else if (!native && getComputedStyle(el).cursor === 'pointer' &&
             (!el.parentElement || getComputedStyle(el.parentElement).cursor !== 'pointer')) {
      reason = 'cursor:pointer';
    }
    if (native) reason = reason || 'native';
    if (!reason) continue;
    if (!native && (el.querySelector(NATIVE) || el.parentElement?.closest(NATIVE))) continue;
    candidates.push({ ...describe(el), reason, focusable: el.tabIndex >= 0 });
  }
  return { candidates, positive };
}"""
)

_BLUR_JS = """
() => {
  const a = document.activeElement;
  if (a && a !== document.body) a.blur();
  const now = document.activeElement;
  return !now || now === document.body;
}
"""

_REFOCUS_JS = """
(selector) => {
  const el = document.querySelector(selector);
  if (el) el.focus({ preventScroll: true });
}
"""


def changed_pixels(before: bytes, after: bytes) -> int:
    """Number of pixels whose grayscale difference exceeds _PIXEL_DELTA."""
    with Image.open(io.BytesIO(before)) as a_img, Image.open(io.BytesIO(after)) as b_img:
        a = a_img.convert("RGB")
        b = b_img.convert("RGB")
        if a.size != b.size:
            return a.size[0] * a.size[1]
        histogram = ImageChops.difference(a, b).convert("L").histogram()
        return sum(histogram[_PIXEL_DELTA + 1 :])


async def _focus_visibility(
    page: Page, info: dict[str, Any], settings: Settings
) -> tuple[bool | None, int]:
    box = info["bbox"]
    x = max(0.0, box["x"] - _PAD)
    y = max(0.0, box["y"] - _PAD)
    width = min(settings.viewport_width - x, box["width"] + 2 * _PAD)
    height = min(settings.viewport_height - y, box["height"] + 2 * _PAD)
    if width <= 1 or height <= 1:
        return None, 0
    clip: FloatRect = {"x": x, "y": y, "width": width, "height": height}
    focused = await page.screenshot(clip=clip, animations="disabled", caret="hide")
    blurred = await page.evaluate(_BLUR_JS)
    unfocused = await page.screenshot(clip=clip, animations="disabled", caret="hide")
    await page.evaluate(_REFOCUS_JS, info["selector"])
    if not blurred:
        return None, 0  # a script pulled focus back; cannot compare
    diff = changed_pixels(focused, unfocused)
    return diff >= settings.focus_diff_min_pixels, diff


async def _escape_releases(page: Page, cycle: set[str]) -> bool:
    """After Escape, can Tab leave the cycle? (WCAG 2.1.2 allows a documented exit key.)"""
    await page.keyboard.press("Escape")
    for attempt in range(len(cycle) + 2):
        if attempt:  # check focus right after Escape first, then after each Tab
            await page.keyboard.press("Tab")
        info = cast(dict[str, Any] | None, await page.evaluate(_ACTIVE_JS))
        if info is None or info["selector"] not in cycle:
            return True
    return False


async def keyboard_walk(
    page: Page, *, settings: Settings, max_tabs: int | None = None
) -> KeyboardWalkResult:
    limit = max_tabs if max_tabs is not None else settings.max_tabs
    static = cast(dict[str, list[dict[str, Any]]], await page.evaluate(_STATIC_JS))
    await page.evaluate(_BLUR_JS)
    await page.evaluate("() => window.scrollTo(0, 0)")

    stops: list[FocusStop] = []
    index_of: dict[str, int] = {}
    issues: list[KeyboardIssue] = []
    ended_by: str = "max_tabs"

    for i in range(limit):
        await page.keyboard.press("Tab")
        info = cast(dict[str, Any] | None, await page.evaluate(_ACTIVE_JS))
        if info is None:
            ended_by = "wrapped"
            break
        selector = str(info["selector"])
        if selector in index_of:
            cycle = [s.selector for s in stops[index_of[selector] :]]
            if await _escape_releases(page, set(cycle)):
                ended_by = "cycle_escapable"
            else:
                ended_by = "trap"
                issues.append(
                    KeyboardIssue(
                        kind="focus_trap",
                        selectors=cycle,
                        wcag_sc=KEYBOARD_SC["focus_trap"],
                        confidence="violation",
                        detail=(
                            f"Keyboard focus cycles among {len(cycle)} element(s) and neither "
                            "Tab nor Escape moves it out."
                        ),
                    )
                )
            break
        visible, diff = await _focus_visibility(page, info, settings)
        index_of[selector] = len(stops)
        stops.append(
            FocusStop(
                index=i,
                selector=selector,
                tag=info["tag"],
                role=info["role"],
                name=info["name"],
                bbox=BBox(**info["bbox"]),
                focus_visible=visible,
                changed_pixels=diff,
            )
        )

    for stop in stops:
        if stop.focus_visible is False:
            issues.append(
                KeyboardIssue(
                    kind="invisible_focus",
                    selectors=[stop.selector],
                    wcag_sc=KEYBOARD_SC["invisible_focus"],
                    confidence="violation",
                    detail=(
                        f"No visible focus indicator on '{stop.name or stop.tag}' "
                        f"({stop.changed_pixels} pixels changed when focused)."
                    ),
                )
            )

    visited = set(index_of)
    for cand in static["candidates"]:
        sel = str(cand["selector"])
        if not cand["focusable"]:
            issues.append(
                KeyboardIssue(
                    kind="unreachable_interactive",
                    selectors=[sel],
                    wcag_sc=KEYBOARD_SC["unreachable_interactive"],
                    confidence="candidate" if cand["reason"] == "cursor:pointer" else "violation",
                    detail=(
                        f"'{cand['name'] or cand['tag']}' looks interactive ({cand['reason']}) "
                        "but cannot receive keyboard focus."
                    ),
                )
            )
        elif ended_by == "wrapped" and sel not in visited:
            issues.append(
                KeyboardIssue(
                    kind="unreachable_interactive",
                    selectors=[sel],
                    wcag_sc=KEYBOARD_SC["unreachable_interactive"],
                    confidence="candidate",
                    detail=f"'{cand['name'] or cand['tag']}' was never reached by Tab.",
                )
            )

    for pos in static["positive"]:
        issues.append(
            KeyboardIssue(
                kind="positive_tabindex",
                selectors=[str(pos["selector"])],
                wcag_sc=KEYBOARD_SC["positive_tabindex"],
                confidence="candidate",
                detail="Positive tabindex overrides the natural focus order.",
            )
        )

    return KeyboardWalkResult(
        url=page.url,
        max_tabs=limit,
        stops=stops,
        issues=issues,
        ended_by=cast(Any, ended_by),
    )
