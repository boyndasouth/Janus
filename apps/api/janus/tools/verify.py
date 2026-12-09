"""apply_and_retest: the deterministic Verifier (SPEC §6 agent 8).

For each page a proposal touches, on a fresh guarded page load:
1. run the checks on the unpatched page (the fair "before" for this load)
2. screenshot the targets
3. apply the patch to the live DOM (replace outerHTML / set attributes / inject CSS)
4. re-run the same checks, screenshot again
5. compare: the targeted findings must be gone and nothing new may appear

Findings are matched to the patched elements by DOM identity in the page (selectors change
when an element is replaced), and "new" is counted per rule/kind outside the targets, so
selector drift can't hide a regression. No LLM is involved anywhere here.

Checks: axe (full page) and the aria snapshot (which includes the placeholder-only-label DOM
check) run on every page. keyboard_walk runs when a keyboard finding is targeted, because it
takes seconds; the final combined re-audit runs all three.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import httpx
from playwright.async_api import Browser, FloatRect, Page
from playwright.async_api import Error as PlaywrightError

from janus.agents.fixability import AXE_ALT_RULES, check_for
from janus.core.config import Settings
from janus.core.failures import describe_tool_error
from janus.core.ssrf import Resolver, UrlRejectedError, system_resolver
from janus.models.aria import AriaSnapshotResult, Confidence
from janus.models.axe import AxeResult
from janus.models.evidence import EvidenceItem
from janus.models.keyboard import KeyboardWalkResult
from janus.models.remediation import (
    AppliedEdit,
    CheckResult,
    FindingOutcome,
    FindingStatus,
    FixProposal,
    NewViolation,
    PatchEdit,
    Target,
    Verification,
    VerifyStatus,
)
from janus.tools.aria import aria_snapshot
from janus.tools.axe import run_axe
from janus.tools.browser import PageSession, open_page
from janus.tools.consent import consent_banner_hidden
from janus.tools.dom_js import LABEL_TEXT_JS, SELECTOR_JS
from janus.tools.keyboard import keyboard_walk

log = logging.getLogger(__name__)

VERIFY_ERRORS: tuple[type[Exception], ...] = (
    UrlRejectedError,
    PlaywrightError,
    httpx.HTTPError,
    TimeoutError,
)
BEFORE, AFTER = "__janusBefore", "__janusAfter"
_PAD = 8
_CLIP_HTML = 300

_MARK_JS = """
({ selectors, key, after }) => {
  window[key] = selectors.map((s) => {
    try { return document.querySelector(s); } catch (e) { return null; }
  });
  window[after] = [...window[key]];
  // markup before any check runs (axe can leave e.g. an empty style attribute behind)
  window.__janusOriginal = new Map(
    window[key].filter((n) => n).map((n) => [n, n.outerHTML]));
  return window[key].map((n) => n !== null);
}
"""

_APPLY_JS = (
    "({ edits, before, after, clipAt }) => {"
    + SELECTOR_JS
    + r"""
  const clip = (el, html) => {
    if (el === document.documentElement || el === document.body || html.length > clipAt) {
      const end = html.indexOf('>');
      return end < 0 ? html : html.slice(0, end + 1);
    }
    return html;
  };
  const replaced = new Map();
  const out = [];
  for (const e of edits) {
    let nodes;
    try { nodes = document.querySelectorAll(e.selector); } catch (err) {
      out.push({ error: `selector ${e.selector} is not valid CSS` });
      continue;
    }
    if (nodes.length !== 1) {
      out.push({ error: `selector ${e.selector} matched ${nodes.length} elements, not 1` });
      continue;
    }
    const el = nodes[0];
    const original = window.__janusOriginal && window.__janusOriginal.get(el);
    const beforeHtml = clip(el, original || el.outerHTML);
    let node = el;
    if (e.kind === 'html') {
      const t = document.createElement('template');
      t.innerHTML = e.after_html;
      const kids = [...t.content.childNodes].filter(
        (n) => n.nodeType === 1 || (n.nodeType === 3 && n.textContent.trim()));
      if (kids.length !== 1 || kids[0].nodeType !== 1) {
        out.push({ error: `after_html for ${e.selector} did not parse to exactly one element` });
        continue;
      }
      node = kids[0];
      // targets inside the replaced element follow it to the same place in the replacement
      // (the combined re-audit applies an outer fix before the fixes inside it)
      const inside = (window[after] || window[before] || []).filter(
        (m) => m && m !== el && el.contains(m));
      el.replaceWith(node);
      replaced.set(el, node);
      for (const m of inside) {
        let found = node;
        const path = [];
        for (let x = m; x !== el; x = x.parentElement) {
          path.unshift([...x.parentElement.children].indexOf(x));
        }
        for (const i of path) found = found && found.children[i];
        if (found && found.tagName === m.tagName) replaced.set(m, found);
      }
    } else {
      for (const name of e.remove) el.removeAttribute(name);
      for (const [name, value] of Object.entries(e.set)) el.setAttribute(name, value);
    }
    out.push({ selector: e.selector, new_selector: sel(node), before_html: beforeHtml,
               after_html: clip(node, node.outerHTML) });
  }
  // cumulative: several apply calls (the combined re-audit) keep re-pointing targets
  window[after] = (window[after] || window[before] || []).map((n) => (n && replaced.get(n)) || n);
  return out;
}
"""
)

# Labels of the form controls among (or inside) the marked nodes whose text repeats another
# visible element near the control: the M5 gap where wrapping a field in
# <label>Topic …</label> verified while <span>Topic</span> stayed on screen.
_DUPLICATE_LABEL_JS = (
    "({ key }) => {"
    + SELECTOR_JS
    + LABEL_TEXT_JS
    + r"""
  const controls = new Set();
  for (const n of window[key] || []) {
    if (!n || !n.isConnected) continue;
    if (isControl(n)) controls.add(n);
    if (n.matches('label') && n.control) controls.add(n.control);
    n.querySelectorAll(CONTROL).forEach((c) => controls.add(c));
  }
  const dups = [];
  for (const c of controls) {
    const labels = [...(c.labels || [])];
    for (const id of (c.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)) {
      const t = document.getElementById(id);
      if (t) labels.push(t);
    }
    const scope = (c.parentElement && c.parentElement.parentElement) || document.body;
    for (const label of labels) {
      if (!isVisible(label)) continue;
      const own = label.cloneNode(true);
      own.querySelectorAll(CONTROL + ', button, option').forEach((x) => x.remove());
      const text = norm(own.textContent || '');
      const k = labelKey(text);
      if (!k) continue;
      for (const el of scope.querySelectorAll('*')) {
        if (el === c || el.contains(c) || c.contains(el)) continue;
        if (labels.some((l) => l === el || l.contains(el) || el.contains(l))) continue;
        if (!isVisible(el) || labelKey(el.innerText || '') !== k) continue;
        dups.push({ text, selector: sel(el) });
        break;
      }
    }
  }
  return { controls: controls.size, dups };
}
"""
)

_MATCH_JS = """
({ selectors, key, indexes }) => {
  const all = window[key] || [];
  const targets = (indexes ? indexes.map((i) => all[i]) : all).filter((n) => n && n.isConnected);
  return selectors.map((s) => {
    let el;
    try { el = document.querySelector(s); } catch (e) { return false; }
    if (!el) return false;
    return targets.some((t) => t === el || t.contains(el));
  });
}
"""

_RECT_JS = """
({ key, focus }) => {
  const nodes = (window[key] || []).filter((n) => n && n.isConnected).slice(0, 3);
  if (!nodes.length) return null;
  nodes[0].scrollIntoView({ block: 'center', inline: 'nearest' });
  if (focus && typeof nodes[0].focus === 'function') nodes[0].focus({ preventScroll: true });
  const rects = nodes.map((n) => n.getBoundingClientRect()).filter((r) => r.width && r.height);
  if (!rects.length) return null;
  const x = Math.min(...rects.map((r) => r.left)), y = Math.min(...rects.map((r) => r.top));
  const r = Math.max(...rects.map((q) => q.right)), b = Math.max(...rects.map((q) => q.bottom));
  return { x, y, width: r - x, height: b - y, vw: window.innerWidth, vh: window.innerHeight };
}
"""


# ---- findings on one page state ---------------------------------------------------------


@dataclass
class PageFindings:
    axe: AxeResult
    aria: AriaSnapshotResult
    keyboard: KeyboardWalkResult | None = None


@dataclass(frozen=True)
class Found:
    """One finding instance."""

    source: str
    """axe, axe-review (axe 'needs review'), aria or keyboard."""
    kind: str
    selector: str | None
    confidence: Confidence
    detail: str = ""


def instances(found: PageFindings) -> list[Found]:
    out: list[Found] = []
    for f in found.axe.violations:
        confidence: Confidence = "best_practice" if f.best_practice else "violation"
        out += [Found("axe", f.rule_id, " ".join(n.target), confidence, f.help) for n in f.nodes]
    for f in found.axe.incomplete:
        out += [Found("axe-review", f.rule_id, " ".join(n.target), "candidate") for n in f.nodes]
    for i in found.aria.issues:
        out.append(Found("aria", i.kind, i.selector, i.confidence, i.detail))
    if found.keyboard is not None:
        for k in found.keyboard.issues:
            out += [Found("keyboard", k.kind, s, k.confidence, k.detail) for s in k.selectors]
    return out


async def collect(page: Page, *, settings: Settings, keyboard: bool) -> PageFindings:
    axe = await run_axe(page, settings=settings)
    aria = await aria_snapshot(page, settings=settings)
    walk = None
    if keyboard:
        # same conditions as detection: a known consent banner is hidden for the walk only
        async with consent_banner_hidden(page):
            walk = await keyboard_walk(page, settings=settings)
    return PageFindings(axe=axe, aria=aria, keyboard=walk)


async def matches(
    page: Page, selectors: list[str], key: str, indexes: list[int] | None = None
) -> dict[str, bool]:
    """selector -> does it resolve to a marked target (or something inside one)? `indexes`
    limits the targets to those positions of the marked list."""
    unique = list(dict.fromkeys(selectors))
    if not unique:
        return {}
    hits = cast(
        list[bool],
        await page.evaluate(_MATCH_JS, {"selectors": unique, "key": key, "indexes": indexes}),
    )
    return dict(zip(unique, hits, strict=True))


def check_kind(check: str) -> tuple[str, str]:
    """check name -> (finding source, kind) as produced by `instances`."""
    if check == "placeholder":
        return "aria", "placeholder_as_label"
    source, _, kind = check.partition(":")
    return source, kind


@dataclass
class Count:
    targeted: int = 0
    review: int = 0
    """Targeted axe 'needs review' instances (indeterminate)."""

    @property
    def total(self) -> int:
        return self.targeted + self.review


async def count_targeted(
    page: Page, found: list[Found], checks: set[str], key: str, indexes: list[int] | None = None
) -> dict[str, Count]:
    hit = await matches(page, [i.selector for i in found if i.selector], key, indexes)
    counts = {c: Count() for c in checks}
    for inst in found:
        if not (inst.selector and hit.get(inst.selector)):
            continue
        for check in checks:
            source, kind = check_kind(check)
            if inst.kind != kind:
                continue
            if inst.source == source:
                counts[check].targeted += 1
            elif source == "axe" and inst.source == "axe-review":
                counts[check].review += 1
    return counts


def kind_total(found: list[Found], check: str) -> int:
    source, kind = check_kind(check)
    return sum(i.source == source and i.kind == kind for i in found)


def spread(
    check: str,
    before: list[Found],
    after: list[Found],
    targeted_before: int,
    targeted_after: int,
) -> int:
    """How many more elements *other than the targets* fail the targeted rule after the patch
    (a fix that moves a problem instead of solving it, e.g. renumbering one heading so the
    next one now skips a level)."""
    off_before = kind_total(before, check) - targeted_before
    off_after = kind_total(after, check) - targeted_after
    return max(0, off_after - off_before)


def new_findings(
    before: list[Found], after: list[Found], targeted_kinds: set[tuple[str, str]]
) -> tuple[list[Found], list[Found]]:
    """(new violations, new warnings): per (source, kind), what the after-state has beyond the
    before-state. Targeted kinds are judged by their own check; axe 'needs review' items never
    count."""

    def key(inst: Found) -> tuple[str, str]:
        return inst.source, inst.kind

    grew = Counter(map(key, after)) - Counter(map(key, before))
    before_ids = {(i.source, i.kind, i.selector) for i in before}
    violations: list[Found] = []
    warnings: list[Found] = []
    for k, n in grew.items():
        if k in targeted_kinds or k[0] == "axe-review":
            continue
        candidates = [i for i in after if key(i) == k]
        fresh = [i for i in candidates if (i.source, i.kind, i.selector) not in before_ids]
        for inst in (fresh or candidates)[:n]:
            (violations if inst.confidence == "violation" else warnings).append(inst)
    return violations, warnings


# ---- applying ---------------------------------------------------------------------------


@dataclass
class Applied:
    edits: list[AppliedEdit] = field(default_factory=list[AppliedEdit])
    errors: list[str] = field(default_factory=list[str])


async def mark_targets(page: Page, selectors: list[str], key: str = BEFORE) -> list[bool]:
    """Remember the elements behind `selectors` (under BEFORE, with a copy under AFTER that
    apply_patches re-points at replacements)."""
    return cast(
        list[bool],
        await page.evaluate(_MARK_JS, {"selectors": selectors, "key": key, "after": AFTER}),
    )


@dataclass(frozen=True)
class DuplicateLabels:
    controls: int
    """Form controls among (or inside) the marked nodes."""
    dups: list[tuple[str, str]]
    """(label text, selector of the visible element that repeats it)."""


async def duplicate_labels(page: Page, key: str) -> DuplicateLabels:
    raw = cast(dict[str, Any], await page.evaluate(_DUPLICATE_LABEL_JS, {"key": key}))
    return DuplicateLabels(
        controls=int(raw["controls"]),
        dups=[(str(d["text"]), str(d["selector"])) for d in raw["dups"]],
    )


def duplicate_label_check(
    page_index: int, before: DuplicateLabels, after: DuplicateLabels
) -> CheckResult | None:
    """`label:duplicate-text`: fails when the patch leaves a label repeating visible text
    beside its control (and that duplicate was not already on the page)."""
    if not after.controls:
        return None
    known = {t.lower() for t, _ in before.dups}
    new = [(t, s) for t, s in after.dups if t.lower() not in known]
    detail = ""
    if new:
        text, where = new[0]
        detail = (
            f"label repeats visible text {text!r} ({where}), so it shows twice; turn that text "
            "into the label (<label for>) or point aria-labelledby at it instead"
        )
    return CheckResult(
        page_index=page_index,
        check="label:duplicate-text",
        before=len(before.dups),
        after=len(after.dups),
        detail=detail,
    )


async def apply_patches(
    page: Page, page_index: int, edits: Sequence[PatchEdit], css: Sequence[str]
) -> Applied:
    """Apply edits (in order) and CSS to the live DOM. Targets marked under BEFORE are
    re-pointed at their replacements under AFTER."""
    payload = {
        "edits": [
            {
                "selector": e.selector,
                "kind": e.kind,
                "after_html": e.after_html or "",
                "set": e.set,
                "remove": e.remove,
            }
            for e in edits
        ],
        "before": BEFORE,
        "after": AFTER,
        "clipAt": _CLIP_HTML,
    }
    raw = cast(list[dict[str, Any]], await page.evaluate(_APPLY_JS, payload))
    out = Applied()
    for r in raw:
        if "error" in r:
            out.errors.append(str(r["error"]))
        else:
            out.edits.append(AppliedEdit(page_index=page_index, **r))
    for block in css:
        await page.add_style_tag(content=block)
    return out


async def screenshot_targets(page: Page, key: str, path: Path, *, focus: bool) -> str | None:
    rect = cast(
        dict[str, float] | None, await page.evaluate(_RECT_JS, {"key": key, "focus": focus})
    )
    if rect is None:
        return None
    x = max(0.0, rect["x"] - _PAD)
    y = max(0.0, rect["y"] - _PAD)
    clip: FloatRect = {
        "x": x,
        "y": y,
        "width": max(1.0, min(rect["vw"], rect["x"] + rect["width"] + _PAD) - x),
        "height": max(1.0, min(rect["vh"], rect["y"] + rect["height"] + _PAD) - y),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    await page.screenshot(path=str(path), clip=clip)
    return path.as_posix()


# ---- one page ---------------------------------------------------------------------------


@dataclass
class PageVerdict:
    status: VerifyStatus
    reasons: list[str]
    checks: list[CheckResult] = field(default_factory=list[CheckResult])
    new: list[NewViolation] = field(default_factory=list[NewViolation])
    warnings: list[str] = field(default_factory=list[str])
    applied: list[AppliedEdit] = field(default_factory=list[AppliedEdit])
    evidence: list[str] = field(default_factory=list[str])
    findings: list[FindingOutcome] = field(default_factory=list[FindingOutcome])


_VISION_REASON = (
    "alt text from the Vision Inspector applied with no new violations; whether it describes "
    "the image accurately can't be checked by code"
)
_JUDGMENT_REASON = (
    "applied with no new violations; this issue came from a specialist's judgment with no "
    "automated re-check"
)


def finding_check(e: EvidenceItem) -> str:
    """The check that decides one finding: `vision` for alt text (axe only sees that alt
    exists), otherwise `check_for`."""
    if e.source == "axe" and e.kind in AXE_ALT_RULES:
        return "vision"
    return check_for(e)


def outcome(e: EvidenceItem, status: FindingStatus, reason: str) -> FindingOutcome:
    return FindingOutcome(
        evidence_id=e.id, kind=e.kind, page_index=e.page_index, status=status, reason=reason
    )


def finding_outcomes(
    mine: list[EvidenceItem], status: VerifyStatus, reasons: list[str], results: list[CheckResult]
) -> list[FindingOutcome]:
    """Per-finding outcomes of one page's verdict. A rejected patch rejects every finding;
    otherwise each finding is verified unless its own check is soft or undetermined."""
    if status == "rejected":
        why = "; ".join(reasons)
        return [outcome(e, "rejected", why) for e in mine]
    by_check = {r.check: r for r in results}
    if any(finding_check(e) == "vision" for e in mine):
        # The page's patch uses the Vision Inspector's alt text: any name check that now passes
        # (a link named by its image) is only as good as that unchecked text.
        return [outcome(e, "needs_human", _VISION_REASON) for e in mine]
    out: list[FindingOutcome] = []
    for e in mine:
        check = finding_check(e)
        result = by_check.get(check)
        if check == "vision":
            out.append(outcome(e, "needs_human", _VISION_REASON))
        elif check == "judgment":
            out.append(outcome(e, "needs_human", _JUDGMENT_REASON))
        elif result is None:
            out.append(outcome(e, "needs_human", "no automated check covers this finding"))
        elif not result.determinate:
            out.append(outcome(e, "needs_human", f"{check}: {result.detail}"))
        else:
            out.append(outcome(e, "verified", "the finding is gone after the patch"))
    return out


async def _keyboard_failure(
    page: Page, check: str, walk: KeyboardWalkResult
) -> tuple[str | None, bool]:
    """Keyboard conditions an issue count alone can't show: (failure or None, determinate)."""
    kind = check.partition(":")[2]
    hit = await matches(page, [s.selector for s in walk.stops], AFTER)
    reached = [s for s in walk.stops if hit.get(s.selector)]
    if kind in ("unreachable_interactive", "focus_removed", "invisible_focus") and not reached:
        return "the target is not reached by Tab after the patch", True
    if kind == "invisible_focus":
        if any(s.focus_visible is False for s in reached):
            return "the target still has no visible focus indicator", True
        if any(s.focus_visible is None for s in reached):
            return None, False
    return None, True


async def retest_page(
    page: Page,
    page_index: int,
    proposal: FixProposal,
    targeted: list[EvidenceItem],
    targets: list[Target],
    *,
    settings: Settings,
    shots: Path | None,
    fresh: Callable[[], AbstractAsyncContextManager[PageSession]] | None = None,
) -> PageVerdict:
    """Steps 1-5 on an already loaded page. When keyboard checks run and `fresh` is given, the
    patch is applied on a second fresh load: a keyboard walk that tabbed past the end of the
    page leaves focus outside the document, so a second walk on the same page finds nothing."""
    mine = [e for e in targeted if e.page_index == page_index]
    wanted = {check_for(e) for e in mine}
    soft = wanted & {"vision", "judgment"}
    checks = wanted - soft
    if any(e.source == "axe" and e.kind in AXE_ALT_RULES for e in mine):
        soft.add("vision")  # axe sees that alt text exists, not whether it is accurate
    keyboard = any(c.startswith("keyboard:") for c in checks)
    selectors = [t.selector for t in targets if t.page_index == page_index]
    edits = [e for e in proposal.edits if e.page_index == page_index]
    selectors += [e.selector for e in edits if e.selector not in selectors]

    await mark_targets(page, selectors, BEFORE)
    found_before = instances(await collect(page, settings=settings, keyboard=keyboard))
    counts_before = await count_targeted(page, found_before, checks, BEFORE)
    evidence: list[str] = []
    stem = f"{proposal.cluster_id}-a{proposal.attempt}-p{page_index}"
    if shots is not None:
        shot = await screenshot_targets(page, BEFORE, shots / f"{stem}-before.png", focus=keyboard)
        evidence += [shot] if shot else []

    if keyboard and fresh is not None:
        async with fresh() as second:
            await mark_targets(second.page, selectors, BEFORE)
            return await _patch_and_judge(
                second.page, page_index, proposal, edits, checks, soft, keyboard,
                found_before, counts_before, evidence, mine, settings=settings, shots=shots,
            )  # fmt: skip
    return await _patch_and_judge(
        page, page_index, proposal, edits, checks, soft, keyboard,
        found_before, counts_before, evidence, mine, settings=settings, shots=shots,
    )  # fmt: skip


async def _patch_and_judge(
    page: Page,
    page_index: int,
    proposal: FixProposal,
    edits: list[PatchEdit],
    checks: set[str],
    soft: set[str],
    keyboard: bool,
    found_before: list[Found],
    counts_before: dict[str, Count],
    evidence: list[str],
    mine: list[EvidenceItem],
    *,
    settings: Settings,
    shots: Path | None,
) -> PageVerdict:
    stem = f"{proposal.cluster_id}-a{proposal.attempt}-p{page_index}"
    dup_before = await duplicate_labels(page, BEFORE)
    applied = await apply_patches(page, page_index, edits, [proposal.css] if proposal.css else [])
    if applied.errors:
        reasons = [f"patch could not be applied: {applied.errors[0]}"]
        return PageVerdict(
            status="rejected",
            reasons=reasons,
            applied=applied.edits,
            evidence=evidence,
            findings=finding_outcomes(mine, "rejected", reasons, []),
        )

    after = await collect(page, settings=settings, keyboard=keyboard)
    found_after = instances(after)
    counts_after = await count_targeted(page, found_after, checks, AFTER)
    if shots is not None:
        shot = await screenshot_targets(page, AFTER, shots / f"{stem}-after.png", focus=keyboard)
        evidence += [shot] if shot else []

    results: list[CheckResult] = []
    failed: list[str] = []
    unsure: list[str] = []
    for check in sorted(checks):
        b, a = counts_before[check], counts_after[check]
        determinate, detail = True, ""
        failure = (
            f"{check} still fails on the target ({b.total} → {a.targeted})" if a.targeted else None
        )
        if b.total == 0:
            determinate = False
            detail = "the finding did not reproduce on a fresh load, so the fix can't be confirmed"
        elif a.review:
            determinate = False
            detail = "axe needs a manual review of the target after the patch"
        if check.startswith("keyboard:") and after.keyboard is not None and failure is None:
            extra, sure = await _keyboard_failure(page, check, after.keyboard)
            if extra:
                failure = f"{check}: {extra}"
            elif not sure:
                determinate, detail = False, "focus visibility could not be determined"
        moved = spread(check, found_before, found_after, b.targeted, a.targeted)
        if failure is None and moved:
            failure = f"{check} now fails on {moved} other element(s)"
        if failure:
            failed.append(failure)
        elif not determinate:
            unsure.append(f"{check}: {detail}")
        results.append(
            CheckResult(
                page_index=page_index,
                check=check,
                before=b.total,
                after=a.total,
                determinate=determinate,
                detail=failure or detail,
            )
        )

    dup_check = duplicate_label_check(page_index, dup_before, await duplicate_labels(page, AFTER))
    if dup_check is not None:
        results.append(dup_check)
        if dup_check.detail:
            failed.append(dup_check.detail)

    new, warn = new_findings(found_before, found_after, {check_kind(c) for c in checks})
    new_violations = [
        NewViolation(
            page_index=page_index,
            source=cast(Any, i.source),
            kind=i.kind,
            target=i.selector or "(page)",
            detail=i.detail[:200],
        )
        for i in new
    ]
    warnings = [f"new {i.confidence} finding: {i.source} {i.kind} on {i.selector}" for i in warn]

    reasons: list[str] = []
    status: VerifyStatus
    if failed or new_violations:
        status = "rejected"
        reasons += failed
        reasons += [f"new violation: {v.source} '{v.kind}' on {v.target}" for v in new_violations]
    elif unsure:
        status = "needs_human"
        reasons += unsure
    elif soft or not checks:
        status = "needs_human"
        if "vision" in soft:
            reasons.append(_VISION_REASON)
        if "judgment" in soft:
            reasons.append(_JUDGMENT_REASON)
        if not soft:
            reasons.append("no automated check covers this issue on this page")
    else:
        status = "verified"
        reasons.append("targeted findings are gone and no new violations appeared")
    return PageVerdict(
        status=status,
        reasons=reasons,
        checks=results,
        new=new_violations,
        warnings=warnings,
        applied=applied.edits,
        evidence=evidence,
        findings=finding_outcomes(mine, status, reasons, results),
    )


# ---- whole proposal ---------------------------------------------------------------------


def combine(verdicts: list[PageVerdict], pages: list[int]) -> Verification:
    statuses = {v.status for v in verdicts}
    status: VerifyStatus = (
        "rejected"
        if "rejected" in statuses
        else "needs_human"
        if "needs_human" in statuses
        else "verified"
    )
    chosen = [v for v in verdicts if v.status == status] or verdicts
    reason = "; ".join(dict.fromkeys(r for v in chosen for r in v.reasons))
    checks = [c for v in verdicts for c in v.checks]
    return Verification(
        status=status,
        reason=reason[:1_000],
        checks=checks,
        violations_before=sum(c.before for c in checks),
        violations_after=sum(c.after for c in checks),
        new_violations=[n for v in verdicts for n in v.new],
        warnings=[w for v in verdicts for w in v.warnings],
        applied=[a for v in verdicts for a in v.applied],
        evidence=[e for v in verdicts for e in v.evidence],
        pages=pages,
        findings=[f for v in verdicts for f in v.findings],
    )


async def apply_and_retest(
    urls: dict[int, str],
    proposal: FixProposal,
    targeted: list[EvidenceItem],
    targets: list[Target],
    *,
    browser: Browser,
    settings: Settings,
    resolver: Resolver = system_resolver,
    evidence_dir: Path | None = None,
) -> Verification:
    """Verify one proposal on each page it touches (each on a fresh, SSRF-guarded load)."""
    touched = {e.page_index for e in proposal.edits} | {t.page_index for t in targets}
    pages = [p for p in sorted(touched) if p in urls][: settings.verify_max_pages_per_fix]
    if not pages:
        return Verification(status="needs_human", reason="no audited page to verify on")
    limit = asyncio.Semaphore(max(1, settings.verify_parallelism))

    async def one(page_index: int) -> PageVerdict:
        def load() -> AbstractAsyncContextManager[PageSession]:
            return open_page(
                urls[page_index], browser=browser, settings=settings, resolver=resolver
            )

        async with limit:
            try:
                async with load() as session:
                    return await retest_page(
                        session.page,
                        page_index,
                        proposal,
                        targeted,
                        targets,
                        settings=settings,
                        shots=evidence_dir,
                        fresh=load,
                    )
            except VERIFY_ERRORS as exc:
                log.warning(
                    "verify %s on page %s: %s: %s",
                    proposal.cluster_id, page_index, type(exc).__name__, exc,
                )  # fmt: skip
                failure = describe_tool_error(exc)
                why = f"verification could not run on page {page_index}. {failure.message}"
                return PageVerdict(
                    status="needs_human",
                    reasons=[why],
                    findings=[
                        outcome(e, "needs_human", why)
                        for e in targeted
                        if e.page_index == page_index
                    ],
                )

    verdicts = await asyncio.gather(*(one(p) for p in pages))
    return combine(list(verdicts), pages)


# ---- combined re-audit (all verified fixes together) -------------------------------------


@dataclass
class FixOnPage:
    cluster_id: str
    edits: list[PatchEdit]
    css: str | None
    checks: set[str]
    selectors: list[str]


@dataclass
class Reaudit:
    after: PageFindings
    failed: dict[str, str] = field(default_factory=dict[str, str])
    """cluster id -> why its fix did not hold up with the others applied."""
    new: list[Found] = field(default_factory=list[Found])


_DEPTHS_JS = """
(key) => (window[key] || []).map((n) => {
  if (!n) return null;
  let depth = 0;
  for (let x = n; x; x = x.parentElement) depth++;
  return depth;
})
"""


async def outer_first(
    page: Page, fixes: list[FixOnPage], spans: list[list[int]]
) -> list[FixOnPage]:
    """Fixes ordered by the shallowest element they target, so a fix that replaces an element
    is applied before the fixes inside it (which still find their targets in the
    replacement). Fixes that don't overlap keep their order."""
    depths = cast(list[int | None], await page.evaluate(_DEPTHS_JS, BEFORE))

    def shallowest(n: int) -> int:
        found = [d for i in spans[n] if i < len(depths) and (d := depths[i]) is not None]
        return min(found, default=1 << 30)

    order = sorted(range(len(fixes)), key=shallowest)
    return [fixes[n] for n in order]


async def reaudit_page(
    load: Callable[[], AbstractAsyncContextManager[PageSession]],
    fixes: list[FixOnPage],
    *,
    page_index: int,
    settings: Settings,
) -> Reaudit:
    """Load the page fresh twice: once as it is, once with every fix applied in order; run
    axe, the aria snapshot and the keyboard walk on both."""
    selectors: list[str] = []
    spans: list[list[int]] = []
    for fix in fixes:
        spans.append(list(range(len(selectors), len(selectors) + len(fix.selectors))))
        selectors += fix.selectors
    targeted_before: dict[str, int] = {}
    async with load() as first:
        await mark_targets(first.page, selectors, BEFORE)
        found_before = instances(await collect(first.page, settings=settings, keyboard=True))
        for fix, span in zip(fixes, spans, strict=True):
            counts = await count_targeted(first.page, found_before, fix.checks, BEFORE, span)
            for check, n in counts.items():
                targeted_before[check] = targeted_before.get(check, 0) + n.targeted
    async with load() as second:
        page = second.page
        await mark_targets(page, selectors, BEFORE)
        failed: dict[str, str] = {}
        for fix in await outer_first(page, fixes, spans):
            applied = await apply_patches(page, page_index, fix.edits, [fix.css] if fix.css else [])
            if applied.errors:
                failed[fix.cluster_id] = (
                    f"could not be applied together with the other fixes: {applied.errors[0]}"
                )
        after = await collect(page, settings=settings, keyboard=True)
        found_after = instances(after)
        targeted_after: dict[str, int] = {}
        for fix, span in zip(fixes, spans, strict=True):
            counts = await count_targeted(page, found_after, fix.checks, AFTER, span)
            for check, n in counts.items():
                targeted_after[check] = targeted_after.get(check, 0) + n.targeted
            if fix.cluster_id in failed or not fix.checks:
                continue
            still = sorted(c for c, n in counts.items() if n.targeted)
            if still:
                failed[fix.cluster_id] = (
                    f"with all fixes applied together, {', '.join(still)} fails again"
                )
        for check in sorted(targeted_after.keys() | targeted_before.keys()):
            moved = spread(
                check,
                found_before,
                found_after,
                targeted_before.get(check, 0),
                targeted_after.get(check, 0),
            )
            if not moved:
                continue
            for fix in fixes:
                if check in fix.checks and fix.cluster_id not in failed:
                    failed[fix.cluster_id] = (
                        f"with all fixes applied together, {check} now fails on {moved} other "
                        "element(s)"
                    )
    kinds = {check_kind(c) for f in fixes for c in f.checks}
    new, _ = new_findings(found_before, found_after, kinds)
    return Reaudit(after=after, failed=failed, new=new)
