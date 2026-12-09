"""Which findings a DOM patch can fix, how each is verified, and which need a human.

Decided by code before any Fix Author call, so issues that no patch can fix (a focus trap made
by a script, an image nobody has looked at) cost no request and are reported honestly.

Check names (used by the Verifier, `janus/tools/verify.py`):
- `axe:<rule>`        the axe rule must have no node on the target any more
- `keyboard:<kind>`   keyboard_walk must no longer report that kind for the target
- `aria:<kind>`       the aria snapshot analysis must report fewer findings of that kind
- `placeholder`       the placeholder-only-label DOM check must no longer return the target
- `vision`            alt text taken from the Vision Inspector: applied, but its accuracy
                      can't be checked by code -> always needs a human
- `judgment`          a specialist's judgment with no deterministic check -> needs a human
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from janus.models.agents import IssueCluster
from janus.models.dom import ElementSnapshot
from janus.models.evidence import EvidenceItem
from janus.models.remediation import (
    FindingOutcome,
    FindingStatus,
    PatchType,
    RemediationItem,
    Target,
)

_HA: tuple[PatchType, ...] = ("html", "attr")
_ATTR: tuple[PatchType, ...] = ("attr",)
_HTML: tuple[PatchType, ...] = ("html",)
_CSS: tuple[PatchType, ...] = ("css",)

AXE_FIXES: dict[str, tuple[PatchType, ...]] = {
    # names and labels
    "label": _HA,
    "select-name": _HA,
    "button-name": _HA,
    "link-name": _HA,
    "input-button-name": _HA,
    "aria-input-field-name": _HA,
    "aria-toggle-field-name": _HA,
    "aria-command-name": _HA,
    "aria-tooltip-name": _HA,
    "label-content-name-mismatch": _HA,
    "frame-title": _ATTR,
    # language
    "html-has-lang": _ATTR,
    "html-lang-valid": _ATTR,
    "html-xml-lang-mismatch": _ATTR,
    "valid-lang": _ATTR,
    # colour
    "color-contrast": _CSS,
    "link-in-text-block": _CSS,
    # structure
    "landmark-one-main": _HTML,
    "region": _HTML,
    "landmark-no-duplicate-main": _HTML,
    "landmark-unique": _ATTR,
    "heading-order": _HTML,
    "empty-heading": _HA,
    "page-has-heading-one": _HTML,
    "list": _HTML,
    "listitem": _HTML,
    "definition-list": _HTML,
    "dlitem": _HTML,
    "nested-interactive": _HTML,
    # attributes
    "tabindex": _ATTR,
    "duplicate-id": _ATTR,
    "duplicate-id-active": _ATTR,
    "duplicate-id-aria": _ATTR,
    "aria-allowed-attr": _HA,
    "aria-allowed-role": _HA,
    "aria-hidden-focus": _HA,
    "aria-prohibited-attr": _HA,
    "aria-required-attr": _HA,
    "aria-required-children": _HA,
    "aria-required-parent": _HA,
    "aria-roles": _HA,
    "aria-valid-attr": _HA,
    "aria-valid-attr-value": _HA,
    "autocomplete-valid": _ATTR,
}
# Alt text: patched only with the Vision Inspector's description of an image it has seen.
AXE_ALT_RULES: frozenset[str] = frozenset(
    {"image-alt", "input-image-alt", "role-img-alt", "svg-img-alt", "area-alt", "object-alt"}
)

TOOL_FIXES: dict[str, tuple[PatchType, ...]] = {
    # keyboard_walk
    "invisible_focus": _CSS,
    "focus_removed": _HA,
    "unreachable_interactive": _HTML,
    "positive_tabindex": _ATTR,
    # aria snapshot
    "unnamed_button": _HA,
    "unnamed_link": _HA,
    "unnamed_form_control": _HA,
    "generic_link_text": _HA,
    "placeholder_as_label": _HA,
    "skipped_heading_level": _HTML,
    "missing_h1": _HTML,
    "multiple_h1": _HTML,
    "no_main_landmark": _HTML,
    "duplicate_landmark_unlabeled": _ATTR,
    # specialist judgments (no deterministic re-check)
    "ambiguous_link_text": _HA,
    "aria_misuse": _HA,
    "heading_not_descriptive": _HTML,
}
JUDGMENT_ONLY: frozenset[str] = frozenset(
    {"ambiguous_link_text", "aria_misuse", "heading_not_descriptive"}
)
VISION_ALT_KINDS: frozenset[str] = frozenset(
    {
        "alt_missing",
        "alt_not_descriptive",
        "alt_inaccurate",
        "alt_should_be_empty",
        "decorative_but_meaningful",
    }
)

HUMAN_ONLY: dict[str, str] = {
    "focus_trap": "the trap is created by a script; a DOM patch can't remove event handlers",
    "illogical_focus_order": "focus order follows the layout; fixing it needs a design change",
    "image_of_text": "text in an image needs the real text and a design change",
    "document-title": "the page title lives in <head>, outside what Janus patches",
    "meta-viewport": "the viewport setting lives in <head>, outside what Janus patches",
    "meta-refresh": "timed refresh is set in <head> or by a script",
    "bypass": "a skip link or landmarks need a template change",
    "video-caption": "captions must be written for the media",
    "audio-caption": "captions or a transcript must be written for the media",
    "scrollable-region-focusable": "scrollable regions need a keyboard design decision",
}
ALT_NEEDS_VISION = "alt text needs someone who has seen the image (the Vision Inspector didn't)"
NO_ELEMENT = (
    "the accessibility tree doesn't say which element this is, so no patch can target it; a "
    "person needs to find and fix it"
)
# Kinds the Fix Author has fixed and the Verifier has verified on the fixtures (each one has an
# `expect: verified` seed in fixtures/expected.yaml that verified in the last full eval; a test
# keeps it that way, which is why `region` is not here: its only seed never verifies). When the Fix
# Author declines an issue with one of these kinds on its first try, the issue gets one more
# call on the next model in the chain (scan_flow._author_fixes).
RETRY_ON_DECLINE: frozenset[str] = frozenset(
    {
        "html-has-lang",
        "label",
        "select-name",
        "button-name",
        "link-name",
        "heading-order",
        "focus_removed",
    }
)


def retry_on_decline(kinds: list[str]) -> bool:
    return any(k in RETRY_ON_DECLINE for k in kinds)


# Accessibility-tree findings carry no DOM selector; axe reports the same problem per element.
COVERED_BY_AXE: dict[str, str] = {
    "unnamed_button": "button-name",
    "unnamed_link": "link-name",
    "unnamed_form_control": "label / select-name",
    "skipped_heading_level": "heading-order",
    "no_main_landmark": "landmark-one-main",
    "missing_h1": "page-has-heading-one",
    "duplicate_landmark_unlabeled": "landmark-unique",
}


def check_for(item: EvidenceItem) -> str:
    """The deterministic check that shows whether this finding is gone."""
    if item.kind in VISION_ALT_KINDS:
        return "vision"
    if item.source == "axe":
        return f"axe:{item.kind}"
    if item.source == "keyboard":
        return f"keyboard:{item.kind}"
    if item.kind == "placeholder_as_label":
        return "placeholder"
    if item.kind in JUDGMENT_ONLY or ":j" in item.id:
        return "judgment"
    return f"aria:{item.kind}"


@dataclass(frozen=True)
class ClusterFixContext:
    """What the Fix Author was shown for one cluster: the validators' ground truth."""

    cluster_id: str
    patch_types: frozenset[str]
    snapshots: dict[tuple[int, str], ElementSnapshot]
    alt_values: dict[tuple[int, str], str] = field(default_factory=dict[tuple[int, str], str])
    """(page, image selector) -> the only alt text allowed (the Vision Inspector's)."""


@dataclass(frozen=True)
class FixContext:
    clusters: dict[str, ClusterFixContext]
    max_diff_chars: int
    max_css_chars: int


def allowed_alt(verdict: str, suggested: str | None) -> str | None:
    """The alt text a fix may use for an image the Vision Inspector judged."""
    if verdict == "should_be_decorative":
        return ""
    return suggested.strip() if suggested and suggested.strip() else None


def plan_cluster(
    cluster: IssueCluster,
    evidence: dict[str, EvidenceItem],
    *,
    alt_values: dict[tuple[int, str], str],
    max_pages: int,
) -> RemediationItem:
    """Decide what can be attempted for one cluster (no LLM)."""
    kinds: list[str] = []
    human: dict[str, str] = {}
    types: list[PatchType] = []
    targets: list[Target] = []
    targeted: list[str] = []
    unknown: list[str] = []
    covered: list[str] = []
    pages: list[int] = []
    untargeted: list[FindingOutcome] = []

    def left(e: EvidenceItem, status: FindingStatus, reason: str, **kw: Any) -> None:
        untargeted.append(
            FindingOutcome(
                evidence_id=e.id, kind=e.kind, page_index=e.page_index, status=status,
                reason=reason, **kw,
            )
        )  # fmt: skip

    for eid in cluster.evidence_ids:
        item = evidence.get(eid)
        if item is None:
            continue
        if item.kind in HUMAN_ONLY:
            human[item.kind] = HUMAN_ONLY[item.kind]
            left(item, "needs_human", HUMAN_ONLY[item.kind])
            continue
        allowed: tuple[PatchType, ...] | None
        if (item.source == "axe" and item.kind in AXE_ALT_RULES) or item.kind in VISION_ALT_KINDS:
            allowed = _ATTR
            selectors = [s for s in item.selectors if (item.page_index, s) in alt_values]
            if not selectors:
                human[item.kind] = ALT_NEEDS_VISION
                left(item, "needs_human", ALT_NEEDS_VISION)
                continue
        else:
            allowed = AXE_FIXES.get(item.kind) if item.source == "axe" else None
            allowed = allowed or TOOL_FIXES.get(item.kind)
            if allowed is None:
                unknown.append(item.kind)
                left(item, "not_attempted", "no automatic fix yet")
                continue
            selectors = list(item.selectors)
            if not selectors:
                if item.kind in COVERED_BY_AXE:
                    covered.append(item.kind)
                    rules = COVERED_BY_AXE[item.kind]
                    left(
                        item, "not_attempted", f"covered by the axe {rules} finding",
                        covered_by=[r.strip() for r in rules.split("/")],
                    )  # fmt: skip
                else:
                    human[item.kind] = NO_ELEMENT
                    left(item, "needs_human", NO_ELEMENT)
                continue
        patch_types: tuple[PatchType, ...] = allowed
        if item.page_index not in pages:
            if len(pages) >= max_pages:
                left(item, "not_attempted", "its page is beyond the fix limit for one issue")
                continue
            pages.append(item.page_index)
        targeted.append(item.id)
        kinds += [item.kind] if item.kind not in kinds else []
        for patch_type in patch_types:
            if patch_type not in types:
                types.append(patch_type)
        for selector in selectors:
            target = Target(page_index=item.page_index, selector=selector)
            if target not in targets:
                targets.append(target)

    item = RemediationItem(
        cluster_id=cluster.id,
        kinds=kinds,
        # Kinds with no automatic fix stay as they were: if the rest of the issue is fixed, it
        # must not read as verified (the Triage Lead can merge them into a fixable issue).
        human_kinds=sorted(set(human) | (set(unknown) if targets else set())),
        patch_types=types,
        targets=targets,
        evidence_ids=targeted,
        untargeted=untargeted,
    )
    if targets:
        return item
    if human:
        reasons = "; ".join(f"{k}: {v}" for k, v in sorted(human.items()))
        return item.model_copy(
            update={"status": "needs_human", "reason": reasons, "routed_without_ai": True}
        )
    if covered:
        rules = ", ".join(sorted({COVERED_BY_AXE[k] for k in covered}))
        why = (
            "the accessibility tree doesn't identify the element; axe reports the same problem "
            f"per element ({rules}), so a fix for that finding fixes this too"
        )
    elif unknown:
        why = f"no automatic fix for: {', '.join(sorted(set(unknown)))}"
    else:
        why = "no evidence to fix"
    return item.model_copy(
        update={"status": "not_attempted", "reason": why, "routed_without_ai": True}
    )
