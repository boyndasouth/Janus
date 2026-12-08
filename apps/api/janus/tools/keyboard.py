"""keyboard_walk: Tab through a page and record focus order, visibility, traps, unreachable items.

Known limits (reported to agents, never hidden): listeners added with addEventListener on
non-focusable elements are only caught via cursor/role/onclick heuristics; shadow-DOM selectors
are not unique across shadow roots.
"""

from __future__ import annotations

import io
import time
from typing import Any, cast

from PIL import Image, ImageChops
from playwright.async_api import FloatRect, Page

from janus.core.config import Settings
from janus.models.keyboard import (
    KEYBOARD_SC,
    BBox,
    FocusStop,
    KeyboardIssue,
    KeyboardWalkResult,
)
from janus.tools.dom_js import SELECTOR_JS

_PAD = 8
_PIXEL_DELTA = 16  # per-pixel luminance change that counts as "changed"

_HELPERS = (
    SELECTOR_JS
    + r"""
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
)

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
    const item = { ...describe(el), reason, focusable: el.tabIndex >= 0 };
    if (el.matches('input[type=radio]') && el.name) {
      // Tab reaches one radio per group; arrow keys move between the rest.
      const scope = el.form || document;
      item.group = [...scope.querySelectorAll('input[type=radio]')]
        .filter((r) => r.name === el.name && r.form === el.form).map(sel);
    }
    candidates.push(item);
  }
  return { candidates, positive };
}"""
)

# Capture-phase listener on document: runs before the element's own onfocus handler, so an
# element that immediately blurs itself (onFocus="blur()") is still recorded.
_TRACK_JS = (
    "() => {"
    + _HELPERS
    + """
  if (window.__ccFocus) return;
  window.__ccFocus = { n: 0, info: null };
  document.addEventListener('focus', (e) => {
    const t = e.target;
    if (t && t.nodeType === 1) {
      resetSel();  // the DOM may have changed since the last focus event
      window.__ccFocus.n += 1;
      window.__ccFocus.info = describe(t);
    }
  }, true);
}"""
)

_FOCUS_SEQ_JS = "() => window.__ccFocus ? window.__ccFocus.n : 0"
_LAST_FOCUS_JS = "() => window.__ccFocus ? window.__ccFocus.info : null"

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


# Tabs that may stay on one element (moving between its own parts) before it counts as a cycle.
_MAX_INNER_TABS = 10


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
    started = time.monotonic()
    static = cast(dict[str, list[dict[str, Any]]], await page.evaluate(_STATIC_JS))
    await page.evaluate(_BLUR_JS)
    await page.evaluate("() => window.scrollTo(0, 0)")

    await page.evaluate(_TRACK_JS)

    stops: list[FocusStop] = []
    index_of: dict[str, int] = {}
    removed: dict[str, dict[str, Any]] = {}
    issues: list[KeyboardIssue] = []
    ended_by: str = "max_tabs"
    past_end = 0  # consecutive Tabs that left focus on <body> with no element focused
    inner = 0  # consecutive Tabs that stayed on the last stop
    inner_total = 0  # all such Tabs: not counted in stop indexes (no gap at the control)

    for i in range(limit):
        if time.monotonic() - started >= settings.keyboard_walk_max_s:
            # Huge pages: each stop's focus screenshots get slow. Keep what was walked
            # rather than lose the whole walk to the check's time limit.
            ended_by = "time_limit"
            break
        seq_before = cast(int, await page.evaluate(_FOCUS_SEQ_JS))
        await page.keyboard.press("Tab")
        info = cast(dict[str, Any] | None, await page.evaluate(_ACTIVE_JS))
        if info is None:
            seq_after = cast(int, await page.evaluate(_FOCUS_SEQ_JS))
            last = cast(dict[str, Any] | None, await page.evaluate(_LAST_FOCUS_JS))
            if seq_after > seq_before and last is not None:
                # Something received focus and a script removed it at once. Chromium keeps
                # the sequential-focus starting point there, so the next Tab moves on.
                removed.setdefault(str(last["selector"]), last)
                past_end = 0
                continue
            past_end += 1  # past the last focusable element (browser UI / document)
            if past_end >= 2 or not stops:
                ended_by = "wrapped"
                break
            continue
        selector = str(info["selector"])
        if stops and selector == stops[-1].selector and inner < _MAX_INNER_TABS:
            # Tab moved between the parts of one native control (a date input's fields,
            # media controls): focus stays on the element, so it is not a cycle yet.
            inner += 1
            inner_total += 1
            continue
        inner = 0
        if selector in index_of:
            if past_end and index_of[selector] == 0:
                ended_by = "wrapped"  # came back around to the first stop
                break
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
        past_end = 0
        visible, diff = await _focus_visibility(page, info, settings)
        index_of[selector] = len(stops)
        stops.append(
            FocusStop(
                index=i - inner_total,
                selector=selector,
                tag=info["tag"],
                role=info["role"],
                name=info["name"],
                bbox=BBox(**info["bbox"]),
                focus_visible=visible,
                changed_pixels=diff,
            )
        )

    for sel, info in removed.items():
        issues.append(
            KeyboardIssue(
                kind="focus_removed",
                selectors=[sel],
                wcag_sc=KEYBOARD_SC["focus_removed"],
                confidence="violation",
                detail=(
                    f"'{info.get('name') or info.get('tag')}' loses keyboard focus as soon as it "
                    "receives it (a script calls blur()), so keyboard users can't see or use it."
                ),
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

    visited = set(index_of) | set(removed)
    for cand in static["candidates"]:
        sel = str(cand["selector"])
        group = cast(list[str], cand.get("group", []))  # the other radios of its group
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
        elif ended_by == "wrapped" and sel not in visited and not visited & set(group):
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
