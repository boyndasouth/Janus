"""Re-scan comparison (janus/compare.py): matching by page, rule and element."""

from __future__ import annotations

from janus.compare import FindingRow, PageRow, compare_scans, may_differ

HOME, ABOUT, BLOG = "https://a.gov/", "https://a.gov/about", "https://a.gov/blog"


def row(
    kind: str,
    selectors: list[str],
    *,
    page: str = HOME,
    source: str = "axe",
    confidence: str = "violation",
    instances: int | None = None,
    eid: str | None = None,
    sc: list[str] | None = None,
) -> FindingRow:
    return FindingRow(
        evidence_id=eid or f"{source}:p0:{kind}",
        page_url=page,
        source=source,
        kind=kind,
        confidence=confidence,
        wcag_sc=sc if sc is not None else ["1.1.1"],
        impact="serious",
        selectors=selectors,
        instances=instances if instances is not None else len(selectors) or 1,
    )


PAGES = [PageRow(HOME, "audited")]


def test_elements_are_matched_by_selector() -> None:
    earlier = [row("image-alt", ["#a", "#b"]), row("label", ["#email"], sc=["4.1.2"])]
    later = [row("image-alt", ["#b", "#c"])]
    c = compare_scans(PAGES, PAGES, earlier, later).checked
    assert [(f.kind, f.selectors) for f in c.no_longer_detected] == [
        ("image-alt", ["#a"]),
        ("label", ["#email"]),
    ]
    assert [(f.kind, f.selectors) for f in c.new] == [("image-alt", ["#c"])]
    assert [(f.kind, f.selectors) for f in c.still_detected] == [("image-alt", ["#b"])]
    assert (c.counts.no_longer_detected, c.counts.new, c.counts.still_detected) == (2, 1, 1)
    assert not any(f.count_only for f in [*c.no_longer_detected, *c.new, *c.still_detected])


def test_a_moved_element_reads_as_one_gone_and_one_new() -> None:
    c = compare_scans(
        PAGES,
        PAGES,
        [row("link-name", ["li:nth-child(2) > a"])],
        [row("link-name", ["li:nth-child(3) > a"])],
    ).checked
    assert (c.counts.no_longer_detected, c.counts.new, c.counts.still_detected) == (1, 1, 0)


def test_truncated_lists_are_compared_by_count() -> None:
    earlier = [row("color-contrast", ["#a", "#b"], instances=12)]
    later = [row("color-contrast", ["#a"], instances=9)]
    c = compare_scans(PAGES, PAGES, earlier, later).checked
    assert (c.counts.no_longer_detected, c.counts.new, c.counts.still_detected) == (3, 0, 9)
    assert all(f.count_only for f in [*c.no_longer_detected, *c.still_detected])
    assert c.no_longer_detected[0].selectors == ["#b"]


def test_findings_without_elements_are_compared_by_presence() -> None:
    gone = row("no_main_landmark", [], source="aria", sc=[])
    kept = row("keyboard_trap", [], source="keyboard", sc=["2.1.2"])
    c = compare_scans(PAGES, PAGES, [gone, kept], [kept]).checked
    assert [f.kind for f in c.no_longer_detected] == ["no_main_landmark"]
    assert [f.kind for f in c.still_detected] == ["keyboard_trap"]
    assert c.counts.new == 0


def test_only_pages_audited_in_both_scans_are_compared() -> None:
    earlier_pages = [PageRow(HOME, "audited"), PageRow(ABOUT, "audited"), PageRow(BLOG, "audited")]
    later_pages = [PageRow(HOME, "audited"), PageRow(ABOUT, "not_audited")]
    earlier = [row("label", ["#x"], page=ABOUT), row("label", ["#y"], page=BLOG)]
    result = compare_scans(earlier_pages, later_pages, earlier, [])
    assert result.pages_compared == [HOME]
    assert [(p.url, p.earlier, p.later) for p in result.pages_not_compared] == [
        (ABOUT, "audited", "not_audited"),
        (BLOG, "audited", "absent"),
    ]
    # a page the later scan didn't audit is not "no longer detected"
    assert result.checked.counts.no_longer_detected == 0


def test_ai_and_candidate_findings_are_kept_out_of_the_totals() -> None:
    vision = row("alt_not_descriptive", ["#hero"], source="vision", eid="vis:p0:0")
    judged = row("ambiguous_link_text", ["#more"], source="aria", eid="aria:p0:1")
    candidate = row("placeholder_as_label", ["#q"], source="aria", confidence="candidate")
    for f in (vision, judged, candidate, row("x", ["#a"], source="aria", eid="aria:p0:j1")):
        assert may_differ(f)
    assert not may_differ(row("label", ["#email"]))
    result = compare_scans(PAGES, PAGES, [vision, judged, candidate], [])
    assert result.checked.counts.no_longer_detected == 0
    assert result.may_differ.counts.no_longer_detected == 3


def test_same_findings_give_no_changes() -> None:
    rows = [row("label", ["#email"], sc=["4.1.2"]), row("image-alt", ["#a"])]
    c = compare_scans(PAGES, PAGES, rows, rows).checked
    assert (c.counts.no_longer_detected, c.counts.new, c.counts.still_detected) == (0, 0, 2)
    # sorted by success criterion, then rule
    assert [f.kind for f in c.still_detected] == ["image-alt", "label"]
