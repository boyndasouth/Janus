"""Fix Author inputs: what the model is shown, and the validation context built from the same
data, so the validators check exactly what the model saw (`curbcut/agents/fix_rules.py`)."""

from __future__ import annotations

from dataclasses import dataclass, field

from curbcut.agents.fixability import ClusterFixContext, FixContext
from curbcut.core.config import Settings
from curbcut.models.agents import IssueCluster
from curbcut.models.dom import ElementSnapshot
from curbcut.models.evidence import EvidenceItem
from curbcut.models.remediation import Attempt, RemediationItem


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


def fix_context(requests: list[FixRequest], settings: Settings) -> FixContext:
    return FixContext(
        clusters={
            r.cluster.id: ClusterFixContext(
                cluster_id=r.cluster.id,
                patch_types=frozenset(r.plan.patch_types),
                snapshots={(s.page_index, s.selector): s for s in r.snapshots if s.patchable},
                alt_values={(i.page_index, i.selector): i.alt for i in r.images},
            )
            for r in requests
        },
        max_diff_chars=settings.fix_max_diff_chars,
        max_css_chars=settings.fix_max_css_chars,
    )


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _snapshot_lines(snap: ElementSnapshot) -> list[str]:
    shown = "full element" if snap.complete else "opening tag only: attr edits only"
    lines = [f"page {snap.page_index} | {snap.selector} | {shown}", f"  html: {snap.outer_html}"]
    if snap.parent_tag:
        lines.append(f"  parent: {snap.parent_tag}")
    if snap.context_text:
        lines.append(f"  nearby text: {snap.context_text}")
    styles = "; ".join(f"{k}: {v}" for k, v in snap.styles.items() if v)
    if styles:
        lines.append(f"  computed styles: {styles}")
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
    page_data = [line for s in r.snapshots if s.patchable for line in _snapshot_lines(s)]
    for img in r.images:
        alt = "(empty: decorative)" if img.alt == "" else repr(img.alt)
        page_data.append(
            f"vision | page {img.page_index} | {img.selector} | verdict {img.verdict} | "
            f"shows: {img.description} | alt to use: {alt}"
        )
    if r.previous is not None:
        page_data += _previous_lines(r.previous, settings)
    lines += ["<page_data>", *page_data, "</page_data>"]
    return "\n".join(lines)


def render_requests(requests: list[FixRequest], settings: Settings) -> str:
    text = "\n\n".join(render_request(r, settings) for r in requests)
    limit = settings.agent_max_input_chars * 2
    return text if len(text) <= limit else text[: limit - 40] + "\n… (truncated for length)"
