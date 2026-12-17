"""The printable inspector's file (janus/report_print.py): honesty rules, escaping, a
self-contained document, and the cache digest. No browser."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html.parser import HTMLParser

import pytest

from janus.agents.report import deterministic_report
from janus.core.honesty import find_banned
from janus.models.report import Report, ReportIssue
from janus.report_print import (
    PRINT_VERSION,
    SECTION4,
    WITHHELD,
    PrintMeta,
    Screenshot,
    case_number,
    file_name,
    print_html,
    report_digest,
    screenshot_paths,
)
from tests.test_report import label_id, scan_state

SCAN_ID = "1a2b3c4d-0000-4000-8000-000000000000"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2a6d9ea0000000049454e44ae426082"
)

# The web app's inspection wording rule (apps/web/tests/honesty-inspection.test.tsx).
INSPECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bapproved\b",
        r"\bcertif",
        r"passed inspection",
        r"certified accessible",
        r"certificate\b[^.]*\b(?:issued|granted)\b",
    )
]
# Phrases that legitimately match, each with its reason (same rule as the web test).
EXCEPTIONS = [
    "Certificate of Occupancy",  # the certificate's name; it is always stamped withheld
    "this certificate is never issued by a machine",  # the standing rule
    "doesn't certify conformance",  # the report disclaimer denies certification
]


def meta(**over: object) -> PrintMeta:
    base: dict[str, object] = {
        "scan_id": SCAN_ID,
        "start_url": "https://shop.example.gov/",
        "created_at": datetime(2026, 12, 8, 9, 30, tzinfo=UTC),
        "finished_at": datetime(2026, 12, 8, 9, 34, tzinfo=UTC),
    }
    return PrintMeta(**(base | over))  # pyright: ignore[reportArgumentType]


def report_with_shots() -> tuple[Report, dict[str, Screenshot]]:
    state = scan_state(scan_id=SCAN_ID)
    report = deterministic_report(state)
    label = label_id(state)
    fixes = [
        f.model_copy(update={"evidence": ["ev/c1-a2-p0-before.png", "ev/c1-a2-p0-after.png"]})
        if f.cluster_id == label
        else f
        for f in report.verified_fixes
    ]
    report = report.model_copy(update={"verified_fixes": fixes})
    shots = {p: Screenshot(path=p, png=PNG) for f in fixes for p in f.evidence}
    return report, shots


class _Text(HTMLParser):
    """Visible text (what the PDF prints), plus every URL-bearing attribute."""

    def __init__(self) -> None:
        super().__init__()
        self.text: list[str] = []
        self.urls: list[str] = []
        self.tags: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        if tag in ("style", "title"):
            self._skip += 1
        for name, value in attrs:
            if name in ("src", "href", "srcset", "poster", "action") and value is not None:
                self.urls.append(value)
            if name in ("alt", "title") and value:
                self.text.append(value)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "title"):
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.text.append(data)


def parse(html: str) -> _Text:
    parser = _Text()
    parser.feed(html)
    return parser


def test_the_file_keeps_the_honesty_sections() -> None:
    report, shots = report_with_shots()
    html = print_html(report, meta(), shots)
    text = " ".join(parse(html).text)
    assert WITHHELD in text and "Certificate of Occupancy" in text
    assert "never issued by a machine" in text
    assert SECTION4 in text
    for item in report.manual_checklist:
        assert item.title in text
    assert report.disclaimer in text
    assert "JNS-26-1A2B3C4D" in text  # the case number, as on the web


def test_no_banned_or_approving_wording() -> None:
    report, shots = report_with_shots()
    text = " ".join(parse(print_html(report, meta(), shots)).text)
    assert find_banned(text) == []
    # A match is excused only when it lies entirely inside an exception phrase.
    spans = [m.span() for p in EXCEPTIONS for m in re.finditer(re.escape(p), text, re.IGNORECASE)]
    for pattern in INSPECTION_PATTERNS:
        for m in pattern.finditer(text):
            excused = any(s <= m.start() and m.end() <= e for s, e in spans)
            assert excused, f"{pattern.pattern!r} matched {m.group(0)!r}"


def test_self_contained_and_escaped() -> None:
    report, shots = report_with_shots()
    hostile = report.issues[0].model_copy(
        update={
            "title": '<script>alert(1)</script><img src="https://evil.test/x.png">',
            "explanation": "<link rel=stylesheet href=//evil.test/a.css>",
        }
    )
    report = report.model_copy(update={"issues": [hostile, *report.issues[1:]]})
    parsed = parse(print_html(report, meta(start_url='https://x.test/"><b>'), shots))
    assert "script" not in parsed.tags and "link" not in parsed.tags
    assert parsed.urls, "expected screenshots and in-document refs"
    for url in parsed.urls:
        assert url.startswith(("#", "data:image/png;base64,")), url


def test_screenshots_have_alt_text_and_captions() -> None:
    report, shots = report_with_shots()
    html = print_html(report, meta(), shots)
    alts = re.findall(r'<img [^>]*alt="([^"]+)"', html)
    assert len(alts) == 2
    assert alts[0].startswith("Before the correction: screenshot")
    assert alts[1].startswith("After the correction: screenshot")
    assert '<p class="caption">Before the correction</p>' in html
    # No <figure> wrapper: Chromium tags it as a second Figure without /Alt.
    assert "<figure" not in html


def test_purged_screenshots_are_said_not_dropped_silently() -> None:
    report, _ = report_with_shots()
    html = print_html(report, meta(), {})
    assert "<img" not in html
    assert "Screenshots of this correction are no longer kept." in html


def test_no_uppercase_transform() -> None:
    """CSS uppercase is baked into PDF text: bookmarks and screen readers would get capitals."""
    report, shots = report_with_shots()
    assert "uppercase" not in print_html(report, meta(), shots)


def test_headings_are_in_document_order() -> None:
    report, shots = report_with_shots()
    html = print_html(report, meta(), shots)
    levels = [int(n) for n in re.findall(r"<h([1-6])[ >]", html)]
    assert levels[0] == 1 and levels.count(1) == 1
    for prev, cur in zip(levels, levels[1:], strict=False):
        assert cur <= prev + 1, "no skipped heading levels"


def test_digest_tracks_the_printed_content() -> None:
    report, _ = report_with_shots()
    base = report_digest(report, meta())
    assert base == report_digest(report.model_copy(), meta())
    changed = report.model_copy(update={"score_after": 99})
    assert report_digest(changed, meta()) != base
    assert report_digest(report, meta(finished_at=None)) != base
    assert len(base) == 20 and PRINT_VERSION


def test_screenshot_paths_are_capped_and_unique() -> None:
    report, _ = report_with_shots()
    paths = screenshot_paths(report, 1)
    assert paths == ["ev/c1-a2-p0-before.png"]
    assert len(screenshot_paths(report, 10)) == 2


@pytest.mark.parametrize(
    ("created", "expected"),
    [(datetime(2026, 1, 2, tzinfo=UTC), "JNS-26-1A2B3C4D"), (None, "JNS-1A2B3C4D")],
)
def test_case_number_matches_the_web(created: datetime | None, expected: str) -> None:
    assert case_number(SCAN_ID, created) == expected


def test_file_name() -> None:
    assert file_name(meta()) == "janus-inspectors-file-JNS-26-1A2B3C4D.pdf"


def test_unknown_status_is_spelled_out() -> None:
    report, _ = report_with_shots()
    weird: ReportIssue = report.issues[0].model_copy(update={"status": "under_review"})
    html = print_html(report.model_copy(update={"issues": [weird]}), meta())
    assert "under review" in html
