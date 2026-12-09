"""Fix Author inputs: what the model is shown, and the validation context built from the same
data, so the validators check exactly what the model saw (`janus/agents/fix_rules.py`)."""

from __future__ import annotations

from dataclasses import dataclass, field

from janus.agents.fixability import ClusterFixContext, FixContext
from janus.core.config import Settings
from janus.models.agents import IssueCluster
from janus.models.dom import ElementSnapshot
from janus.models.evidence import EvidenceItem
from janus.models.remediation import Attempt, RemediationItem


@dataclass(frozen=True)
class ImageNote:
    """A Vision Inspector judgment for an image the fix may touch."""

    page_index: int
    selector: str
    verdict: str
    description: str
    alt: str
    """The only alt text a fix may use ("" for decorative)."""


@dataclass
class FixRequest:
    cluster: IssueCluster
    plan: RemediationItem
    evidence: list[EvidenceItem]
    snapshots: list[ElementSnapshot]
    why: str = ""
    """The Triage Lead's rationale."""
    images: list[ImageNote] = field(default_factory=list[ImageNote])
    previous: Attempt | None = None
    invalid: str | None = None
    """Validation errors of this issue's draft in the same round (the validation retry)."""
    declined: str | None = None
    """Why the first model declined this issue (the one retry on the next model)."""


def editable_snapshots(snapshots: list[ElementSnapshot]) -> dict[tuple[int, str], ElementSnapshot]:
    """The elements a fix may edit: patchable targets plus the visible text beside a form
    control (shown as full elements, so it can become a <label for>)."""
    out = {(s.page_index, s.selector): s for s in snapshots if s.patchable}
    for snap in list(out.values()):
        for src in snap.label_sources:
            out.setdefault(
                (snap.page_index, src.selector),
                ElementSnapshot(
                    page_index=snap.page_index,
                    selector=src.selector,
                    matches=1,
                    outer_html=src.outer_html,
                    complete=True,
                    parent_tag=snap.parent_tag,
                ),
            )
    return out


def fix_context(requests: list[FixRequest], settings: Settings) -> FixContext:
    return FixContext(
        clusters={
            r.cluster.id: ClusterFixContext(
                cluster_id=r.cluster.id,
                patch_types=frozenset(r.plan.patch_types),
                snapshots=editable_snapshots(r.snapshots),
                alt_values={(i.page_index, i.selector): i.alt for i in r.images},
            )
            for r in requests
        },
        max_diff_chars=settings.fix_max_diff_chars,
        max_css_chars=settings.fix_max_css_chars,
    )


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _snapshot_lines(snap: ElementSnapshot, *, css: bool = False) -> list[str]:
    shown = "full element" if snap.complete else "opening tag only: attr edits only"
    lines = [f"page {snap.page_index} | {snap.selector} | {shown}", f"  html: {snap.outer_html}"]
    if snap.parent_tag:
        lines.append(f"  parent: {snap.parent_tag}")
    if snap.context_text:
        lines.append(f"  nearby text: {snap.context_text}")
    for src in snap.label_sources:
        lines.append(
            f"  visible text beside it (full element, editable): {src.selector} | {src.outer_html}"
        )
    styles = "; ".join(f"{k}: {v}" for k, v in snap.styles.items() if v)
    if styles:
        lines.append(f"  computed styles: {styles}")
    if css and snap.style_rules:
        rules = "; ".join(f"{r.selector} {{ {r.declarations} }}" for r in snap.style_rules)
        lines.append(
            "  page rules that set these styles (a css fix may change one of them, using its "
            f"selector exactly; a rule on {snap.selector} alone loses to a more specific one): "
            + rules
        )
    return lines


def _previous_lines(attempt: Attempt, settings: Settings) -> list[str]:
    p = attempt.proposal
    lines = [f"Previous attempt {p.attempt} ({p.patch_type}) was rejected:"]
    for e in p.edits:
        change = e.after_html if e.kind == "html" else f"set {e.set} remove {e.remove}"
        lines.append(f"  page {e.page_index} | {e.selector}: {change}")
    if p.css:
        lines.append(f"  css: {p.css}")
    reason = attempt.verification.reason if attempt.verification else "no verification"
    lines.append(f"  Verifier: {_clip(reason, settings.fix_feedback_chars)}")
    return lines


def render_request(r: FixRequest, settings: Settings) -> str:
    c = r.cluster
    lines = [
        f"### Issue [{c.id}] {c.title}",
        f"WCAG {', '.join(c.wcag_sc) or 'none (best practice)'} | impact {c.impact} | "
        f"kinds: {', '.join(r.plan.kinds)}",
        f"Allowed patch_type: {', '.join(r.plan.patch_types)}",
    ]
    if c.root_cause:
        lines.append(f"Root cause: {c.root_cause}")
    if r.why:
        lines.append(f"Why it matters: {r.why}")
    lines.append("Findings:")
    targeted = set(r.plan.evidence_ids)
    lines += [
        f"- [{e.id}] page {e.page_index}: {e.detail} (selectors: {', '.join(e.selectors) or '-'})"
        for e in r.evidence
        if e.id in targeted
    ]
    css = "css" in r.plan.patch_types
    page_data = [line for s in r.snapshots if s.patchable for line in _snapshot_lines(s, css=css)]
    for img in r.images:
        alt = "(empty: decorative)" if img.alt == "" else repr(img.alt)
        page_data.append(
            f"vision | page {img.page_index} | {img.selector} | verdict {img.verdict} | "
            f"shows: {img.description} | alt to use: {alt}"
        )
    if r.previous is not None:
        page_data += _previous_lines(r.previous, settings)
    if r.invalid:
        page_data += [
            "Your fix for this issue broke the rules and was not applied:",
            f"  {_clip(r.invalid, settings.fix_feedback_chars)}",
            "  Write a corrected fix, or put the issue in cannot_fix.",
        ]
    if r.declined is not None:
        page_data += [
            "A first attempt declined this issue:",
            f"  {_clip(r.declined, settings.fix_feedback_chars)}",
            "  Issues of this kind are usually fixable with the patch types allowed. Write a fix "
            "if you can; otherwise put the issue in cannot_fix with a short reason.",
        ]
    lines += ["<page_data>", *page_data, "</page_data>"]
    return "\n".join(lines)


def render_requests(requests: list[FixRequest], settings: Settings) -> str:
    text = "\n\n".join(render_request(r, settings) for r in requests)
    limit = settings.agent_max_input_chars * 2
    return text if len(text) <= limit else text[: limit - 40] + "\n… (truncated for length)"
