"""apply_and_retest on fixture pages with hand-written proposals (no LLM)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from playwright.async_api import Browser

from janus.core.config import Settings
from janus.models.evidence import EvidenceItem
from janus.models.remediation import FixProposal, PatchEdit, Target, Verification
from janus.tools.verify import apply_and_retest


def ev(eid: str, source: str, kind: str, selectors: list[str]) -> EvidenceItem:
    return EvidenceItem(
        id=eid, source=source, page_index=0, page_url="u", kind=kind,  # pyright: ignore[reportArgumentType]
        wcag_sc=[], confidence="violation", impact="serious", selectors=selectors,
        instances=len(selectors), detail="d",
    )  # fmt: skip


def _sizes(paths: list[str]) -> list[int]:
    return [Path(p).stat().st_size for p in paths]


def html_edit(selector: str, before: str, after: str) -> PatchEdit:
    return PatchEdit(
        page_index=0, selector=selector, kind="html", before_html=before, after_html=after
    )


def attr_edit(selector: str, **kw: Any) -> PatchEdit:
    return PatchEdit(page_index=0, selector=selector, kind="attr", before_html="", **kw)


def proposal(*edits: PatchEdit, css: str | None = None) -> FixProposal:
    return FixProposal(
        id="c1-a1",
        cluster_id="c1",
        attempt=1,
        patch_type="css" if css else edits[0].kind,
        edits=list(edits),
        css=css,
        rationale="test",
        wcag_sc=[],
    )


async def run(
    browser: Browser,
    settings: Settings,
    base: str,
    page: str,
    fix: FixProposal,
    evidence: list[EvidenceItem],
    shots: Path | None = None,
) -> Verification:
    targets = [Target(page_index=0, selector=s) for e in evidence for s in e.selectors]
    return await apply_and_retest(
        {0: f"{base}/{page}"},
        fix,
        evidence,
        targets,
        browser=browser,
        settings=settings,
        evidence_dir=shots,
    )


EMAIL_HINT = "form > div:nth-of-type(2) > span"


async def test_label_from_visible_text_is_verified(
    browser: Browser, fixture_base_url: str, tool_settings: Settings, tmp_path: Path
) -> None:
    fix = proposal(
        html_edit(
            EMAIL_HINT,
            '<span class="hint">Email</span>',
            '<label class="hint" for="email">Email</label>',
        )
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "01-form-labels.html",
        fix,
        [ev("axe:p0:label", "axe", "label", ["#email"])],
        tmp_path,
    )
    assert v.status == "verified", v.reason
    checks = {c.check: c for c in v.checks}
    assert (checks["axe:label"].before, checks["axe:label"].after) == (1, 0)
    assert checks["label:duplicate-text"].detail == ""
    assert v.new_violations == []
    [applied] = v.applied
    assert applied.after_html == '<label class="hint" for="email">Email</label>'
    assert applied.before_html == '<span class="hint">Email</span>'
    assert len(v.evidence) == 2 and all(n > 0 for n in _sizes(v.evidence))


async def test_wrapping_label_that_repeats_visible_text_is_rejected(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    """The M5 gap: axe passes, but "Topic" would show twice."""
    fix = proposal(
        html_edit(
            "#topic",
            '<select id="topic"><option>Billing</option><option>Support</option></select>',
            '<label>Topic <select id="topic"><option>Billing</option>'
            "<option>Support</option></select></label>",
        )
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "01-form-labels.html",
        fix,
        [ev("axe:p0:select-name", "axe", "select-name", ["#topic"])],
    )
    assert v.status == "rejected", v.reason
    checks = {c.check: c for c in v.checks}
    assert checks["axe:select-name"].after == 0  # axe alone would have verified it
    dup = checks["label:duplicate-text"]
    assert (dup.before, dup.after) == (0, 1)
    assert "repeats visible text 'Topic'" in v.reason


async def test_wrapping_label_without_visible_text_is_verified(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(
        html_edit(
            "#age",
            '<input id="age" type="number" min="18">',
            '<label>Age <input id="age" type="number" min="18"></label>',
        )
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "08-label-duplicates.html",
        fix,
        [ev("axe:p0:label", "axe", "label", ["#age"])],
    )
    assert v.status == "verified", v.reason
    assert {c.check for c in v.checks} == {"axe:label", "label:duplicate-text"}


async def test_label_for_with_a_new_id_is_verified(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(
        html_edit(
            "form > div:nth-of-type(2) > span",
            '<span class="hint">Postcode</span>',
            '<label class="hint" for="postcode">Postcode</label>',
        ),
        attr_edit('input[name="postcode"]', set={"id": "postcode"}),
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "08-label-duplicates.html",
        fix,
        [ev("axe:p0:label", "axe", "label", ['input[name="postcode"]'])],
    )
    assert v.status == "verified", v.reason


async def test_hiding_with_aria_hidden_is_rejected(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    # The validator refuses this before it gets here; the Verifier must catch it too.
    fix = proposal(attr_edit("#email", set={"aria-hidden": "true"}))
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "01-form-labels.html",
        fix,
        [ev("axe:p0:label", "axe", "label", ["#email"])],
    )
    assert v.status == "rejected", v.reason
    assert v.new_violations or "still fails" in v.reason


async def test_ineffective_fix_is_rejected(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(attr_edit("#email", set={"class": "pretty"}))
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "01-form-labels.html",
        fix,
        [ev("axe:p0:label", "axe", "label", ["#email"])],
    )
    assert v.status == "rejected"
    assert "axe:label still fails on the target (1 → 1)" in v.reason


async def test_patch_that_cannot_apply_is_rejected(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(attr_edit("#nope", set={"aria-label": "x"}))
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "01-form-labels.html",
        fix,
        [ev("axe:p0:label", "axe", "label", ["#email"])],
    )
    assert v.status == "rejected"
    assert "could not be applied" in v.reason and "matched 0 elements" in v.reason


async def test_placeholder_label_fix(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(
        html_edit(
            "#phone",
            '<input id="phone" type="tel" placeholder="Phone number">',
            '<label>Phone number <input id="phone" type="tel" placeholder="Phone number"></label>',
        )
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "01-form-labels.html",
        fix,
        [ev("aria:p0:7", "aria", "placeholder_as_label", ["#phone"])],
    )
    assert v.status == "verified", v.reason
    assert [(c.check, c.before, c.after) for c in v.checks] == [
        ("placeholder", 1, 0),
        ("label:duplicate-text", 0, 0),
    ]


async def test_not_reproduced_needs_human(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(attr_edit("#name", set={"autocomplete": "name"}))
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "01-form-labels.html",
        fix,
        [ev("axe:p0:label", "axe", "label", ["#name"])],
    )
    assert v.status == "needs_human"
    assert "did not reproduce" in v.reason


async def test_contrast_css_is_verified(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(css="#low-contrast-text { color: #595959; }")
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "02-contrast.html",
        fix,
        [ev("axe:p0:color-contrast", "axe", "color-contrast", ["#low-contrast-text"])],
    )
    assert v.status == "verified", v.reason
    assert (v.violations_before, v.violations_after) == (1, 0)


async def test_focus_ring_css_is_verified_by_keyboard_walk(
    browser: Browser, fixture_base_url: str, tool_settings: Settings, tmp_path: Path
) -> None:
    fix = proposal(
        css="#nav-home:focus-visible, #nav-about:focus-visible { outline: 3px solid #1a4fa0; }"
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "03-focus-trap-modal.html",
        fix,
        [ev("kb:p0:1", "keyboard", "invisible_focus", ["#nav-home", "#nav-about"])],
        tmp_path,
    )
    assert v.status == "verified", v.reason
    assert [(c.check, c.before, c.after) for c in v.checks] == [("keyboard:invisible_focus", 2, 0)]


async def test_div_to_native_button_is_verified(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    onclick = "document.getElementById('status').textContent = 'Booked'"
    before = f'<div id="fake-button" class="btn" onclick="{onclick}">Book now</div>'
    after = (
        f'<button id="fake-button" type="button" class="btn" onclick="{onclick}">Book now</button>'
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "04-div-button-images.html",
        proposal(html_edit("#fake-button", before, after)),
        [ev("kb:p0:0", "keyboard", "unreachable_interactive", ["#fake-button"])],
    )
    assert v.status == "verified", v.reason


async def test_removing_onfocus_blur_is_verified(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(
        attr_edit("#nav-news", remove=["onfocus"]), attr_edit("#nav-tickets", remove=["onfocus"])
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "06-focus-removed.html",
        fix,
        [
            ev("kb:p0:0", "keyboard", "focus_removed", ["#nav-news"]),
            ev("kb:p0:1", "keyboard", "focus_removed", ["#nav-tickets"]),
        ],
    )
    assert v.status == "verified", v.reason
    assert [(c.check, c.before, c.after) for c in v.checks] == [("keyboard:focus_removed", 2, 0)]


async def test_vision_alt_needs_human(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(attr_edit("#filename-alt", set={"alt": "Calm lake at sunrise"}))
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "04-div-button-images.html",
        fix,
        [ev("vis:p0:0", "vision", "alt_not_descriptive", ["#filename-alt"])],
    )
    assert v.status == "needs_human"
    assert "accurately" in v.reason


async def test_new_violation_is_rejected(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    # Fixes the label, but breaks the page language: a new violation elsewhere.
    fix = proposal(
        html_edit(
            "#email",
            '<input id="email" type="email">',
            '<label>Email <input id="email" type="email"></label>',
        ),
        attr_edit("html", set={"lang": "xx-notalanguage"}),
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "01-form-labels.html",
        fix,
        [ev("axe:p0:label", "axe", "label", ["#email"])],
    )
    assert v.status == "rejected", v.reason
    assert [n.kind for n in v.new_violations] == ["html-lang-valid"]
    assert "new violation: axe 'html-lang-valid'" in v.reason


async def test_unreachable_page_needs_human(browser: Browser, tool_settings: Settings) -> None:
    fix = proposal(attr_edit("#email", set={"aria-label": "Email"}))
    v = await apply_and_retest(
        {0: "http://10.0.0.1/"},
        fix,
        [ev("axe:p0:label", "axe", "label", ["#email"])],
        [Target(page_index=0, selector="#email")],
        browser=browser,
        settings=tool_settings,
    )
    assert v.status == "needs_human"
    assert "verification could not run" in v.reason
    assert "Error" not in v.reason  # a plain message, never the exception class or text


async def test_axe_alt_fix_needs_human_even_when_axe_passes(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(attr_edit("#no-alt", set={"alt": "Red kayak"}))
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "04-div-button-images.html",
        fix,
        [ev("axe:p0:image-alt", "axe", "image-alt", ["#no-alt"])],
    )
    assert v.status == "needs_human"
    assert [(c.check, c.before, c.after) for c in v.checks] == [("axe:image-alt", 1, 0)]
    assert "accurately" in v.reason


async def test_fix_that_moves_the_problem_is_rejected(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    # fixture 07: renumbering only #hours (h3 -> h2) makes #holiday (h4) skip a level
    fix = proposal(
        html_edit(
            "#hours",
            '<h3 id="hours">Opening hours</h3>',
            '<h2 id="hours">Opening hours</h2>',
        )
    )
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "07-fix-traps.html",
        fix,
        [ev("axe:p0:heading-order", "axe", "heading-order", ["#hours"])],
    )
    assert v.status == "rejected", v.reason
    assert "axe:heading-order now fails on 1 other element(s)" in v.reason


async def test_named_icon_link_is_verified(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    fix = proposal(attr_edit("#cart-link", set={"aria-label": "Basket"}))
    v = await run(
        browser,
        tool_settings,
        fixture_base_url,
        "07-fix-traps.html",
        fix,
        [ev("axe:p0:link-name", "axe", "link-name", ["#cart-link"])],
    )
    assert v.status == "verified", v.reason


async def test_combined_reaudit(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    from janus.tools.browser import open_page
    from janus.tools.verify import FixOnPage, reaudit_page

    def load() -> Any:
        return open_page(
            f"{fixture_base_url}/07-fix-traps.html", browser=browser, settings=tool_settings
        )

    good = FixOnPage(
        cluster_id="c1",
        edits=[attr_edit("#cart-link", set={"aria-label": "Basket"})],
        css=None,
        checks={"axe:link-name"},
        selectors=["#cart-link"],
    )
    moved = FixOnPage(
        cluster_id="c2",
        edits=[html_edit("#hours", "", '<h2 id="hours">Opening hours</h2>')],
        css=None,
        checks={"axe:heading-order"},
        selectors=["#hours"],
    )
    result = await reaudit_page(load, [good, moved], page_index=0, settings=tool_settings)
    assert result.failed == {
        "c2": "with all fixes applied together, axe:heading-order now fails on 1 other element(s)"
    }
    assert result.after.keyboard is not None  # the re-audit runs every check
    alone = await reaudit_page(load, [good], page_index=0, settings=tool_settings)
    assert alone.failed == {} and alone.new == []


async def test_combined_reaudit_applies_an_outer_fix_before_the_fix_inside_it(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    """Fixture 05: the <main> fix replaces the content div with a copy that still holds the
    old <h4>; the heading fix inside it must be applied after it, not undone by it."""
    from janus.tools.browser import open_page
    from janus.tools.verify import FixOnPage, reaudit_page

    def load() -> Any:
        return open_page(
            f"{fixture_base_url}/05-structure.html", browser=browser, settings=tool_settings
        )

    main = (
        '<main class="content"><h1>City services</h1><h4 id="skipped">Trash pickup</h4>'
        '<p>Pickup schedules changed this month. To see the new schedule, <a id="cta-1" '
        'href="#trash">click here</a>.</p><p>Permit applications are open. <a id="cta-2" '
        'href="#permits">Click here</a> to apply.</p><p>Report a pothole: <a id="cta-3" '
        'href="#potholes">click here</a>.</p><h2>Parks</h2><h3>Opening hours</h3><p>Parks '
        'open at dawn. See the <a id="good-link" href="#parks">park opening hours</a>.</p>'
        "</main>"
    )
    heading = FixOnPage(
        cluster_id="c3",
        edits=[html_edit("#skipped", "", '<h2 id="skipped">Trash pickup</h2>')],
        css=None,
        checks={"axe:heading-order"},
        selectors=["#skipped"],
    )
    region = FixOnPage(
        cluster_id="c5",
        edits=[html_edit("div", "", main)],
        css=None,
        checks={"axe:region"},
        selectors=["div"],
    )
    result = await reaudit_page(load, [heading, region], page_index=0, settings=tool_settings)
    assert result.failed == {}, result.failed
