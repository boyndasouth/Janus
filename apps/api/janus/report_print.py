"""The inspector's file as a printable HTML document (the source of the report PDF).

Built by code from the stored Report, like the "Inspector's file" tab in the web app, whose
wording it mirrors (apps/web/lib/copy/inspection.ts, FILE/STAMPS/OFFICE): the cover sheet, the
Certificate of Occupancy always stamped withheld, the narrative, violations, corrections that
held (with their before/after screenshots), next steps, rooms, §4 "What automated testing cannot
tell you", the honesty check and the disclaimer.

Self-contained: inline CSS, system fonts, screenshots as data: URIs; no scripts, no links out
of the document. Every value from the report or the site is HTML-escaped.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from janus.models.report import Claim, Report, ReportFix, ReportIssue

PRINT_VERSION = "1"
"""Bump when the print layout or wording changes: cached PDFs are then rendered again."""

# ---- wording (mirrors apps/web/lib/copy/inspection.ts) -------------------------------------

OFFICE = "Janus Office of Web Inspection"
OFFICE_NOTE = (
    "Janus Office of Web Inspection is fictional. Forms JNS-1 and JNS-7 (Rev. 2026) are Janus "
    "forms, not government forms."
)
TITLE = "Inspector's file"
CERTIFICATE = "Certificate of Occupancy"
WITHHELD = "Withheld — pending human inspection"
WITHHELD_BECAUSE = "Why it is withheld"
STANDING_RULE = (
    "Standing rule of this office: automated testing cannot show that a site is accessible, so "
    "this certificate is never issued by a machine."
)
BELOW_LINE = "Do not write below this line"
NARRATIVE_AI = "Inspector's narrative (machine-drafted, reviewed by the honesty check)"
NARRATIVE_TEMPLATE = "Standard findings"
MACHINE_DRAFTED = "Machine-drafted wording, checked by code."
STANDARD = "Written from the office's standard wording."
VIOLATIONS = "Violations on file"
HELD = "Corrections that held on re-inspection"
NEXT_STEPS = "Next steps"
ROOMS = "Rooms inspected"
ROOMS_NOT = "Rooms not inspected"
SECTION4 = "§4 What automated testing cannot tell you"
HONESTY = "Honesty check"
CRITIC_CLEAN = "The Honesty Critic found no claim that goes beyond the data."
CRITIC_OFF = "The Honesty Critic did not run; code checks for wording and numbers still applied."
PARTIAL = "This file is partial:"
STILL_OPEN = "Still open for a person:"
RECHECKED_WITH = "re-inspected with"
BROWSER_CHECKS = "browser checks"
COPY_NOTE = (
    "A copy of the file Janus holds for this case. It is a copy of a record, not a judgment of "
    "the site."
)
NO_SCREENSHOTS = "Screenshots of this correction are no longer kept."

STAMPS = {
    "fixed_verified": ("Re-inspected: passed", "ledger"),
    "partly_fixed": ("Partly corrected", "ledger"),
    "needs_human": ("Referred to human inspector", "ink"),
    "not_attempted": ("No correction attempted", "ink"),
    "open": ("Violation", "red"),
}
FINDING_WORDS = {
    "verified": "re-inspected: passed",
    "needs_human": "referred to human inspector",
    "not_attempted": "no correction attempted",
    "rejected": "re-inspected: failed",
}


@dataclass(frozen=True)
class PrintMeta:
    """What the cover sheet knows about the visit (the report carries no scan metadata)."""

    scan_id: str
    start_url: str
    created_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class Screenshot:
    path: str
    """The evidence path as the report lists it."""
    png: bytes


# ---- helpers --------------------------------------------------------------------------------


def case_number(scan_id: str, created_at: datetime | None) -> str:
    """Same as caseNumber() in the web app: JNS-<yy>-<first 8 hex of the id>."""
    hexpart = scan_id.replace("-", "")[:8].upper()
    return f"JNS-{created_at.year % 100:02d}-{hexpart}" if created_at else f"JNS-{hexpart}"


def _day(value: datetime | None) -> str:
    return f"{value.day} {value:%b} {value.year}" if value else "–"


def _host(url: str) -> str:
    return urlsplit(url).netloc or url


def page_path(url: str) -> str:
    parts = urlsplit(url)
    if not parts.netloc:
        return url
    return parts.netloc if parts.path in ("", "/") else parts.path


def wcag_label(sc: list[str]) -> str:
    return f"WCAG {', '.join(sc)}" if sc else "Best practice"


def _plural(n: int, word: str) -> str:
    return f"{n} {word if n == 1 else word + 's'}"


def referred_line(n: int) -> str:
    if n == 0:
        return "No issue was referred in this visit."
    return f"{_plural(n, 'issue')} referred to a human inspector."


def file_name(meta: PrintMeta) -> str:
    return f"janus-inspectors-file-{case_number(meta.scan_id, meta.created_at)}.pdf"


def report_digest(report: Report, meta: PrintMeta) -> str:
    """Changes when anything printed changes: the report, the cover sheet or the layout."""
    payload = {
        "v": PRINT_VERSION,
        "report": report.model_dump(mode="json"),
        "meta": [meta.scan_id, meta.start_url, _day(meta.created_at), _day(meta.finished_at)],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()[:20]


def screenshot_paths(report: Report, limit: int) -> list[str]:
    """Evidence paths of the corrections that held, in report order, at most `limit`."""
    paths = [p for fix in report.verified_fixes for p in fix.evidence if p.endswith(".png")]
    return list(dict.fromkeys(paths))[:limit]


def _shot_label(path: str) -> str:
    stem = PurePosixPath(path.replace("\\", "/")).stem.lower()
    if stem.endswith("-before"):
        return "Before the correction"
    if stem.endswith("-after"):
        return "After the correction"
    return "Screenshot"


# ---- sections -------------------------------------------------------------------------------


def _refs(refs: list[str], titles: Mapping[str, str]) -> str:
    links = [
        f' <a class="ref" href="#issue-{escape(r)}" title="Issue: {escape(titles[r])}">'
        f"[{escape(r)}]</a>"
        for r in refs
        if r in titles
    ]
    return "".join(links)


def _claims(claims: list[Claim], titles: Mapping[str, str]) -> str:
    items = "".join(f"<li>{escape(c.text)}{_refs(c.refs, titles)}</li>" for c in claims)
    return f'<ul class="claims">{items}</ul>'


def _stamp(word: str, ink: str, *, large: bool = False) -> str:
    size = " stamp-lg" if large else ""
    return f'<span class="stamp stamp-{ink}{size}">{escape(word)}</span>'


def _issue(issue: ReportIssue) -> str:
    word, ink = STAMPS.get(issue.status, (issue.status.replace("_", " "), "ink"))
    stamps = _stamp(word, ink)
    if issue.status == "partly_fixed":
        stamps += " " + _stamp("Referred to human inspector", "ink")
    parts = [
        f'<section class="issue" id="issue-{escape(issue.cluster_id)}">',
        f"<h3>{escape(issue.title)}</h3>",
        f'<p class="status">{stamps} <span class="soft">'
        f"{escape(wcag_label(issue.wcag_sc))} · {escape(issue.impact)}</span></p>",
        f"<p>{escape(issue.explanation)}</p>",
    ]
    if issue.reason and issue.status != "fixed_verified":
        parts.append(f'<p class="soft">{escape(issue.reason)}</p>')
    if issue.status == "partly_fixed" and issue.findings:
        rows = "".join(
            f'<li><span class="mono">{escape(f.kind)}</span>: '
            f"{escape(FINDING_WORDS.get(f.status, f.status))}"
            f"{escape(f' ({f.reason})') if f.reason and f.status != 'verified' else ''}</li>"
            for f in issue.findings
        )
        parts.append(f'<ul class="findings">{rows}</ul>')
    parts.append("</section>")
    return "".join(parts)


def _fix(fix: ReportFix, title: str, shots: Mapping[str, Screenshot]) -> str:
    checks = ", ".join(fix.checks) or BROWSER_CHECKS
    line = (
        f"{escape(fix.patch_type)} change, {_plural(fix.attempts, 'attempt')}; "
        f"{RECHECKED_WITH} {escape(checks)}."
    )
    if fix.still_open:
        line += f" {STILL_OPEN} {escape('; '.join(fix.still_open))}."
    figures: list[str] = []
    listed = [p for p in fix.evidence if p.endswith(".png")]
    for path in listed:
        shot = shots.get(path)
        if shot is None:
            continue
        label = _shot_label(path)
        data = base64.b64encode(shot.png).decode()
        figures.append(
            '<div class="shot">'
            f'<img src="data:image/png;base64,{data}" '
            f'alt="{escape(label)}: screenshot of the element this correction changed, '
            f'for the issue {escape(title)}">'
            f'<p class="caption">{escape(label)}</p>'
            "</div>"
        )
    body = f"<h3>{escape(title)}</h3><p>{line}</p>"
    if figures:
        body += f'<div class="shots">{"".join(figures)}</div>'
    elif listed:
        body += f'<p class="soft">{NO_SCREENSHOTS}</p>'
    return f'<section class="fix">{body}</section>'


def _critic(report: Report) -> str:
    critic = report.critic
    if not critic.ran:
        text = CRITIC_OFF
    elif critic.violations:
        text = f"The Honesty Critic flagged {len(critic.violations)} claim(s)"
        if critic.revised:
            text += "; the report was revised"
        if critic.dropped:
            text += f" and {len(critic.dropped)} claim(s) were dropped"
        text += "."
    else:
        text = CRITIC_CLEAN
    if critic.note:
        text += f" {critic.note}"
    return escape(text)


# ---- the document ---------------------------------------------------------------------------

# No text-transform: Chromium prints the transformed text, so capitals would reach the
# bookmarks and screen readers. No <figure>: it becomes a second Figure without /Alt.
CSS = """
@page { size: A4; }
* { box-sizing: border-box; }
html { color: #1b1a17; background: #ffffff; }
body { margin: 0; font: 10.5pt/1.45 "Archivo", "Liberation Sans", "DejaVu Sans", Arial,
  sans-serif; }
h1, h2, h3 { font-weight: 800; line-height: 1.2; break-after: avoid; }
h1 { font-size: 20pt; margin: 4pt 0 10pt; }
h2 { font-size: 13.5pt; margin: 18pt 0 6pt; padding-top: 6pt; border-top: 1.2pt solid #7a7262; }
h3 { font-size: 11pt; margin: 10pt 0 3pt; }
p { margin: 4pt 0; }
ul { margin: 4pt 0; padding-left: 16pt; }
li { margin: 2pt 0; }
a { color: #1d4a8a; }
.mono, .pages { font-family: "IBM Plex Mono", "DejaVu Sans Mono", "Liberation Mono", monospace;
  font-size: 9.5pt; }
.soft { color: #4a463c; font-size: 9.5pt; }
.office { font-size: 9pt; letter-spacing: .06em; margin: 0; }
.cover { border: 1.5pt solid #1b1a17; padding: 10pt 12pt; }
.cover dl { display: grid; grid-template-columns: repeat(2, 1fr); gap: 4pt 18pt; margin: 0; }
.cover dt { color: #4a463c; font-size: 9pt; }
.cover dd { margin: 0; font-family: "IBM Plex Mono", "DejaVu Sans Mono", monospace;
  font-size: 9.5pt; overflow-wrap: anywhere; }
.certificate { border: 2pt solid #1b1a17; background: #fcfaf4; padding: 8pt 12pt 10pt;
  margin-top: 12pt; break-inside: avoid; }
.certificate h2 { border: 0; margin-top: 0; padding-top: 0; letter-spacing: .02em; }
.stamp { display: inline-block; border: 1.2pt double currentColor; padding: 0 4pt;
  font-size: 8.5pt; font-weight: 700; letter-spacing: .04em; }
.stamp-red { color: #a0161b; }
.stamp-ledger { color: #1d4a8a; }
.stamp-ink { color: #1b1a17; }
.stamp-lg { font-size: 12pt; padding: 2pt 8pt; border-width: 2.5pt; }
.below-line { text-align: center; color: #4a463c; font-size: 9pt; margin: 14pt 0 0;
  border-top: .8pt solid #7a7262; padding-top: 3pt; }
.banner { border-left: 3pt solid #1b1a17; background: #f2e8c4; padding: 5pt 8pt; }
.issue, .fix, .check-item { break-inside: avoid; }
.ref { font-family: "IBM Plex Mono", "DejaVu Sans Mono", monospace; font-size: 9pt; }
.shots { display: flex; flex-wrap: wrap; gap: 8pt; margin-top: 4pt; }
.shot { margin: 0; max-width: 48%; break-inside: avoid; }
.shot img { display: block; max-width: 100%; max-height: 70mm; border: .8pt solid #7a7262; }
p.caption { margin: 2pt 0 0; font-size: 8.5pt; color: #4a463c; }
.disclaimer { border: .8pt solid #7a7262; background: #e6dfcc; padding: 6pt 8pt;
  margin-top: 14pt; font-size: 9.5pt; break-inside: avoid; }
.colophon { margin-top: 10pt; font-size: 8.5pt; color: #4a463c; }
"""


def footer_template(meta: PrintMeta) -> str:
    """Chromium's page footer (outside the document; its own inline styles only)."""
    case = escape(case_number(meta.scan_id, meta.created_at))
    return (
        '<div style="width:100%;font-size:7.5pt;color:#4a463c;padding:0 16mm;'
        "font-family:'Liberation Sans',Arial,sans-serif;display:flex;"
        'justify-content:space-between">'
        f"<span>Janus · {TITLE} · Case No. {case}</span>"
        '<span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span>'
        "</div>"
    )


def print_html(
    report: Report, meta: PrintMeta, screenshots: Mapping[str, Screenshot] | None = None
) -> str:
    shots = screenshots or {}
    titles = {i.cluster_id: i.title for i in report.issues}
    host = _host(meta.start_url)
    case = case_number(meta.scan_id, meta.created_at)
    out: list[str] = [
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">',
        f"<title>{escape(f'{TITLE}, {host}, Case No. {case}')}</title>",
        f"<style>{CSS}</style></head><body><main>",
        '<header class="cover">',
        f'<p class="office">{OFFICE}</p>',
        f"<h1>{TITLE}: {escape(host)}</h1>",
        "<dl>",
    ]
    for term, value in (
        ("Case No.", case),
        ("Premises", meta.start_url),
        ("Inspected", _day(meta.created_at)),
        ("Filed", _day(meta.finished_at)),
    ):
        out.append(f"<div><dt>{term}</dt><dd>{escape(value)}</dd></div>")
    out += [
        "</dl></header>",
        '<section class="certificate" aria-labelledby="certificate-heading">',
        f'<h2 id="certificate-heading">{CERTIFICATE}</h2>',
        f"<p>{_stamp(WITHHELD, 'red', large=True)}</p>",
        f"<p><strong>{WITHHELD_BECAUSE}:</strong> "
        f"{escape(referred_line(len(report.needs_human)))} {STANDING_RULE}</p>",
        "</section>",
        f'<p class="below-line">{BELOW_LINE}</p>',
    ]
    if report.ai_banner:
        out.append(f'<p class="banner">{escape(report.ai_banner)}</p>')
    if report.partial_reason:
        out.append(f'<p class="banner">{PARTIAL} {escape(report.partial_reason)}.</p>')

    origin = MACHINE_DRAFTED if report.origin == "ai" else STANDARD
    if report.origin_note:
        origin += f" {report.origin_note}"
    before = "–" if report.score_before is None else str(report.score_before)
    after = "–" if report.score_after is None else str(report.score_after)
    score = (
        f"Score at initial inspection {before}, at re-inspection {after} ({report.score_method})"
    )
    if report.score_note:
        score += f". {report.score_note}"
    out += [
        "<section>",
        f"<h2>{NARRATIVE_AI if report.origin == 'ai' else NARRATIVE_TEMPLATE}</h2>",
        f'<p class="soft">{escape(origin)}</p>',
        _claims(report.summary, titles),
        f'<p class="soft">{escape(score)}</p>',
        "</section>",
        f"<section><h2>{VIOLATIONS}</h2>",
        *(_issue(i) for i in report.issues),
        "</section>",
    ]
    if report.verified_fixes:
        out.append(f"<section><h2>{HELD}</h2>")
        out += [
            _fix(f, titles.get(f.cluster_id, f.cluster_id), shots) for f in report.verified_fixes
        ]
        out.append("</section>")
    if report.next_steps:
        out += [f"<section><h2>{NEXT_STEPS}</h2>", _claims(report.next_steps, titles), "</section>"]

    pages = "".join(f"<li>{escape(page_path(p))}</li>" for p in report.pages_audited)
    out += [f"<section><h2>{ROOMS}</h2>", f'<ul class="pages">{pages}</ul>']
    if report.pages_not_audited:
        skipped = "".join(
            f'<li><span class="mono">{escape(page_path(p.url))}</span>: {escape(p.reason)}</li>'
            for p in report.pages_not_audited
        )
        out += [f"<h3>{ROOMS_NOT}</h3>", f"<ul>{skipped}</ul>"]
    out.append("</section>")

    out.append(f"<section><h2>{SECTION4}</h2><ul>")
    for item in report.manual_checklist:
        out.append(
            f'<li class="check-item"><strong>{escape(item.title)}</strong> '
            f'<span class="soft">({escape(wcag_label(item.wcag_sc))})</span>'
            f"<br>{escape(item.why)}</li>"
        )
    out += [
        "</ul></section>",
        f"<section><h2>{HONESTY}</h2><p>{_critic(report)}</p></section>",
        f'<p class="disclaimer">{escape(report.disclaimer)}</p>',
        f'<p class="colophon">{COPY_NOTE} {OFFICE_NOTE}</p>',
        "</main></body></html>",
    ]
    return "\n".join(out)
