"""Fix Author rules (code-enforced) and the fixability plan. No browser, no LLM."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from janus.agents.fix_rules import (
    build_proposal,
    changed_chars,
    css_rules,
    parse_fragment,
    validate_output,
)
from janus.agents.fixability import (
    ALT_NEEDS_VISION,
    NO_ELEMENT,
    ClusterFixContext,
    FixContext,
    allowed_alt,
    check_for,
    plan_cluster,
)
from janus.models.agents import IssueCluster
from janus.models.dom import ElementSnapshot, LabelSource, StyleRule
from janus.models.evidence import EvidenceItem
from janus.models.remediation import FixAuthorOutput

EMAIL = '<input id="email" type="email">'
FAKE_BUTTON = (
    '<div id="fake-button" class="btn" '
    "onclick=\"document.getElementById('status').textContent = 'Booked'\">Book now</div>"
)
NEWS = '<a id="nav-news" href="javascript:location.href=\'#news\';" onfocus="blur();">News</a>'


def snap(selector: str, html: str, *, page: int = 0, complete: bool = True, **kw: Any) -> Any:
    return ElementSnapshot(
        page_index=page, selector=selector, matches=kw.pop("matches", 1), outer_html=html,
        complete=complete, parent_tag='<div class="field">', context_text=kw.pop("context", ""),
        **kw,
    )  # fmt: skip


def context(
    *snaps: ElementSnapshot,
    types: tuple[str, ...] = ("html", "attr"),
    alts: dict[tuple[int, str], str] | None = None,
    cid: str = "c1",
) -> FixContext:
    cluster = ClusterFixContext(
        cluster_id=cid,
        patch_types=frozenset(types),
        snapshots={(s.page_index, s.selector): s for s in snaps},
        alt_values=alts or {},
    )
    return FixContext(clusters={cid: cluster}, max_diff_chars=600, max_css_chars=800)


def fix(patch_type: str, cid: str = "c1", **fields: Any) -> FixAuthorOutput:
    return FixAuthorOutput.model_validate(
        {"fixes": [{"cluster_id": cid, "patch_type": patch_type, "rationale": "r", **fields}]}
    )


def html(selector: str, after: str, page: int = 0) -> dict[str, Any]:
    return {"html_edits": [{"page_index": page, "selector": selector, "after_html": after}]}


def attr(selector: str, page: int = 0, **edit: Any) -> dict[str, Any]:
    return {"attr_edits": [{"page_index": page, "selector": selector, **edit}]}


def errors_for(out: FixAuthorOutput, ctx: FixContext) -> str:
    return " | ".join(validate_output(out, ctx))


# ---- label fixes -------------------------------------------------------------------------


HINT = '<span class="hint">Email</span>'
HINT_SEL = "form > div:nth-of-type(2) > span"


def email_with_hint() -> ElementSnapshot:
    return snap(
        "#email", EMAIL, context="Email",
        label_sources=[LabelSource(selector=HINT_SEL, text="Email", outer_html=HINT)],
    )  # fmt: skip


def hint_context(*snaps: ElementSnapshot) -> FixContext:
    """Like the Fix Author's context: the hint beside the control is editable too."""
    from janus.agents.fix_author import editable_snapshots

    cluster = ClusterFixContext(
        cluster_id="c1", patch_types=frozenset({"html", "attr"}),
        snapshots=editable_snapshots(list(snaps)),
    )  # fmt: skip
    return FixContext(clusters={"c1": cluster}, max_diff_chars=600, max_css_chars=800)


def test_wrapping_label_is_valid_without_visible_text_beside_it() -> None:
    ctx = context(snap("#email", EMAIL, context="Contact details"))
    out = fix("html", **html("#email", '<label>Email <input id="email" type="email"></label>'))
    assert validate_output(out, ctx) == []


def test_wrapping_label_that_repeats_visible_text_is_rejected() -> None:
    ctx = hint_context(email_with_hint())
    out = fix("html", **html("#email", '<label>Email: <input id="email" type="email"></label>'))
    errors = errors_for(out, ctx)
    assert "repeats visible text" in errors and HINT_SEL in errors and "label for" in errors


def test_turning_visible_text_into_label_for_is_valid() -> None:
    ctx = hint_context(email_with_hint())
    out = fix("html", **html(HINT_SEL, '<label class="hint" for="email">Email</label>'))
    assert validate_output(out, ctx) == []


def test_html_fix_may_add_an_id_for_the_new_label() -> None:
    ctx = hint_context(email_with_hint())
    out = fix(
        "html",
        **html(HINT_SEL, '<label class="hint" for="em">Email</label>'),
        **attr("#email", set={"id": "em"}),
    )
    assert validate_output(out, ctx) == []


def test_attr_fix_still_takes_only_attr_edits() -> None:
    ctx = hint_context(email_with_hint())
    out = fix(
        "attr",
        **html(HINT_SEL, '<label class="hint" for="email">Email</label>'),
        **attr("#email", set={"title": "Email"}),
    )
    assert "must fill only the attr field" in errors_for(out, ctx)


def test_label_source_selectors_are_shown_but_unrelated_ones_are_not() -> None:
    ctx = hint_context(email_with_hint())
    out = fix("html", **html("form > div:nth-of-type(3) > span", "<label>Other</label>"))
    assert "was not shown" in errors_for(out, ctx)


def test_aria_labelledby_attr_fix_is_valid() -> None:
    ctx = context(snap("#email", EMAIL, context="Email"))
    out = fix("attr", **attr("#email", set={"aria-labelledby": "email-hint"}))
    assert validate_output(out, ctx) == []


@pytest.mark.parametrize("name", ["Email", "email:", "Your email address"])
def test_aria_label_that_repeats_visible_text_beside_the_control_is_rejected(name: str) -> None:
    ctx = hint_context(email_with_hint())
    errors = errors_for(fix("attr", **attr("#email", set={"aria-label": name})), ctx)
    assert "aria-label repeats text already shown beside the control" in errors
    assert HINT_SEL in errors and '<label for="id">' in errors


def test_aria_label_on_a_control_without_visible_text_is_valid() -> None:
    ctx = context(snap("#email", EMAIL, context="Contact details"))
    out = fix("attr", **attr("#email", set={"aria-label": "Email"}))
    assert validate_output(out, ctx) == []


def test_aria_label_beside_unrelated_help_text_is_valid() -> None:
    help_html = '<span class="hint">Format: name@example.org</span>'
    snapshot = snap(
        "#email", EMAIL,
        label_sources=[LabelSource(selector=HINT_SEL, text="Format: name@example.org",
                                   outer_html=help_html)],
    )  # fmt: skip
    out = fix("attr", **attr("#email", set={"aria-label": "Email"}))
    assert validate_output(out, hint_context(snapshot)) == []


def test_aria_labelledby_to_the_visible_text_is_valid() -> None:
    ctx = hint_context(email_with_hint())
    out = fix("attr", **attr("#email", set={"aria-labelledby": "email-hint"}))
    assert validate_output(out, ctx) == []


def test_sibling_label_insertion_is_rejected_with_hint() -> None:
    ctx = context(snap("#email", EMAIL))
    after = '<label for="email">Email</label><input id="email" type="email">'
    errors = errors_for(fix("html", **html("#email", after)), ctx)
    assert "exactly one element" in errors
    assert "turn the visible text beside it into <label for" in errors


def test_stray_text_is_rejected() -> None:
    ctx = context(snap("#email", EMAIL))
    errors = errors_for(fix("html", **html("#email", 'Email <input id="email">')), ctx)
    assert "exactly one element" in errors


# ---- targets and patch types --------------------------------------------------------------


def test_unknown_selector_and_cluster() -> None:
    ctx = context(snap("#email", EMAIL))
    out = fix("attr", **attr("#phone", set={"aria-label": "Phone"}))
    assert "'#phone' on page 0 was not shown" in errors_for(out, ctx)
    other = fix("attr", cid="c9", **attr("#email", set={"aria-label": "Email"}))
    assert "unknown cluster ids" in errors_for(other, ctx)


def test_wrong_page_is_not_shown() -> None:
    ctx = context(snap("#email", EMAIL))
    out = fix("attr", **attr("#email", page=1, set={"aria-label": "Email"}))
    assert "was not shown" in errors_for(out, ctx)


CONTENT = '<div class="content wide"><h1>City services</h1></div>'


def test_simple_selector_naming_one_shown_element_maps_to_it() -> None:
    # fixture 05: axe reports the bare `div`, the model writes `div.content`
    ctx = context(snap("div", CONTENT))
    out = fix(
        "html", **html("div.content", '<main class="content wide"><h1>City services</h1></main>')
    )
    assert validate_output(out, ctx) == []
    assert out.fixes[0].html_edits[0].selector == "div"
    assert validate_output(fix("attr", **attr(".wide.content", set={"lang": "en"})), ctx) == []


@pytest.mark.parametrize(
    "selector",
    ["div.other", "section.content", "#content", "main > div.content", "div.content:hover"],
)
def test_selector_that_does_not_name_the_shown_element_is_not_mapped(selector: str) -> None:
    ctx = context(snap("div", CONTENT))
    out = fix("attr", **attr(selector, set={"lang": "en"}))
    assert "was not shown" in errors_for(out, ctx)


def test_selector_naming_two_shown_elements_is_not_mapped() -> None:
    ctx = context(snap("#a", '<p id="a" class="x">A</p>'), snap("#b", '<p id="b" class="x">B</p>'))
    assert "was not shown" in errors_for(fix("attr", **attr("p.x", set={"lang": "en"})), ctx)
    assert validate_output(fix("attr", **attr("p#b", set={"lang": "en"})), ctx) == []


def test_css_fix_may_change_a_listed_page_rule() -> None:
    rule = StyleRule(selector="#onetrust-banner-sdk .more", declarations="color: #b0b0b0")
    ctx = context(
        snap("#cookie-more", '<a id="cookie-more" class="more">x</a>', style_rules=[rule]),
        types=("css",),
    )
    ok = fix("css", css="#onetrust-banner-sdk .more { color: #595959; }")
    assert validate_output(ok, ctx) == []
    other = fix("css", css=".more { color: #595959; }")
    assert "or a page rule listed for it" in errors_for(other, ctx)
    plain = context(snap("#cookie-more", '<a id="cookie-more">x</a>'), types=("css",))
    assert "listed" not in errors_for(other, plain)


def test_ambiguous_selector_and_incomplete_element() -> None:
    ctx = context(snap("button", "", matches=2), snap("html", '<html lang="en">', complete=False))
    assert "matches 2 elements" in errors_for(
        fix("attr", **attr("button", set={"type": "button"})), ctx
    )
    out = fix("html", **html("html", '<html lang="en"></html>'))
    assert "opening tag" in errors_for(out, ctx)
    assert validate_output(fix("attr", **attr("html", set={"lang": "en"})), ctx) == []


def test_patch_type_and_shape() -> None:
    ctx = context(snap("#email", EMAIL), types=("css",))
    assert "not allowed" in errors_for(fix("attr", **attr("#email", set={"a": "b"})), ctx)
    ctx = context(snap("#email", EMAIL))
    mixed = fix("html", css="#email{color:red}", **html("#email", EMAIL))
    assert "only the html field" in errors_for(mixed, ctx)


def test_duplicates() -> None:
    ctx = context(snap("#email", EMAIL))
    out = FixAuthorOutput.model_validate(
        {
            "fixes": [{"cluster_id": "c1", "patch_type": "attr", "rationale": "r",
                       **attr("#email", set={"aria-label": "Email"})}],
            "cannot_fix": [{"cluster_id": "[c1]", "reason": "x"}],
        }
    )  # fmt: skip
    assert "at most one" in errors_for(out, ctx)


# ---- never hide ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        ('<input id="email" type="email" aria-hidden="true">', "aria-hidden=true"),
        ('<input id="email" type="email" hidden>', "hidden"),
        ('<input id="email" type="email" tabindex="-1">', "tabindex=-1 on a control"),
        ('<input id="email" type="email" style="display: none">', "style display:none"),
        ('<input id="email" type="email" role="presentation">', "role=presentation/none"),
        ('<span id="email">Email</span>', "removes input"),
    ],
)
def test_hiding_is_rejected(after: str, expected: str) -> None:
    ctx = context(snap("#email", EMAIL))
    assert expected in errors_for(fix("html", **html("#email", after)), ctx)


def test_existing_aria_hidden_is_not_counted() -> None:
    before = '<span id="icon" aria-hidden="true">★</span>'
    ctx = context(snap("#icon", before))
    after = '<span id="icon" aria-hidden="true" class="star">★</span>'
    assert validate_output(fix("html", **html("#icon", after)), ctx) == []


def test_attr_edit_adding_aria_hidden_or_removing_href() -> None:
    ctx = context(snap("#nav-news", NEWS))
    out = fix("attr", **attr("#nav-news", set={"aria-hidden": "true"}))
    assert "aria-hidden=true" in errors_for(out, ctx)
    out = fix("attr", **attr("#nav-news", remove=["href"]))
    assert "removes a[href]" in errors_for(out, ctx)


# ---- native over ARIA ---------------------------------------------------------------------


def test_role_button_on_div_is_rejected() -> None:
    ctx = context(snap("#fake-button", FAKE_BUTTON))
    after = FAKE_BUTTON.replace('class="btn"', 'class="btn" role="button" tabindex="0"')
    assert "role=button -> <button>" in errors_for(fix("html", **html("#fake-button", after)), ctx)


def test_div_to_native_button_keeps_existing_onclick() -> None:
    ctx = context(snap("#fake-button", FAKE_BUTTON))
    after = (
        '<button id="fake-button" type="button" class="btn" '
        "onclick=\"document.getElementById('status').textContent = 'Booked'\">Book now</button>"
    )
    assert validate_output(fix("html", **html("#fake-button", after)), ctx) == []


def test_svg_role_img_is_not_a_native_role_violation() -> None:
    # Naming an image is alt text, so the name must still come from the Vision Inspector.
    before = '<svg id="logo"><path d="M0 0"/></svg>'
    after = '<svg id="logo" role="img" aria-label="Janus logo"><path d="M0 0"/></svg>'
    seen = context(snap("#logo", before), alts={(0, "#logo"): "Janus logo"})
    assert validate_output(fix("html", **html("#logo", after)), seen) == []
    unseen = context(snap("#logo", before))
    errors = errors_for(fix("html", **html("#logo", after)), unseen)
    assert "Vision Inspector" in errors and "native" not in errors


# ---- safety -------------------------------------------------------------------------------


def test_added_handlers_scripts_and_js_urls_are_rejected() -> None:
    ctx = context(snap("#email", EMAIL))
    errors = errors_for(
        fix("html", **html("#email", '<input id="email" type="email" onfocus="x()">')), ctx
    )
    assert "event handler" in errors
    errors = errors_for(fix("attr", **attr("#email", set={"onclick": "x()"})), ctx)
    assert "event handler" in errors
    link = context(snap("#a", '<a id="a" href="#x">x</a>'))
    errors = errors_for(fix("attr", **attr("#a", set={"href": "javascript:alert(1)"})), link)
    assert "javascript:" in errors
    wrap = '<label>Email <input id="email" type="email"><script>x()</script></label>'
    assert "<script>" in errors_for(fix("html", **html("#email", wrap)), ctx)


def test_removing_onfocus_blur_is_allowed() -> None:
    ctx = context(snap("#nav-news", NEWS))
    assert validate_output(fix("attr", **attr("#nav-news", remove=["onfocus"])), ctx) == []
    after = NEWS.replace(' onfocus="blur();"', "")
    assert validate_output(fix("html", **html("#nav-news", after)), ctx) == []


def test_bad_attribute_name() -> None:
    ctx = context(snap("#email", EMAIL))
    assert "invalid attribute names" in errors_for(
        fix("attr", **attr("#email", set={"a b": "x"})), ctx
    )


# ---- minimal diffs ------------------------------------------------------------------------


def test_large_diff_is_rejected() -> None:
    ctx = context(snap("#email", EMAIL, context="Email"))
    after = f'<label>{"Long text " * 80}<input id="email" type="email"></label>'
    assert "too large" in errors_for(fix("html", **html("#email", after)), ctx)


def test_changed_chars() -> None:
    assert changed_chars("<div>x</div>", "<main>x</main>") <= 8
    assert changed_chars("abc", "abc") == 0


# ---- alt text -----------------------------------------------------------------------------

IMG = '<img id="filename-alt" src="img/lake.svg" alt="IMG_2041.jpg">'


def test_alt_must_be_vision_text() -> None:
    alts = {(0, "#filename-alt"): "Calm lake at sunrise with pine trees"}
    ctx = context(snap("#filename-alt", IMG), types=("attr",), alts=alts)
    good = fix("attr", **attr("#filename-alt", set={"alt": "Calm lake at sunrise with pine trees"}))
    assert validate_output(good, ctx) == []
    invented = fix("attr", **attr("#filename-alt", set={"alt": "A lake"}))
    errors = errors_for(invented, ctx)
    assert "not written by the Vision Inspector" in errors
    assert "Calm lake at sunrise" in errors
    removed = fix("attr", **attr("#filename-alt", remove=["alt"]))
    assert "must not remove an image's alt" in errors_for(removed, ctx)


def test_alt_without_vision_is_rejected() -> None:
    ctx = context(snap("#filename-alt", IMG), types=("attr", "html"))
    out = fix("attr", **attr("#filename-alt", set={"alt": "Lake"}))
    assert "Vision Inspector" in errors_for(out, ctx)
    out = fix("attr", **attr("#filename-alt", set={"aria-label": "Lake"}))
    assert "Vision Inspector" in errors_for(out, ctx)


def test_decorative_alt() -> None:
    ctx = context(snap("#filename-alt", IMG), types=("attr",), alts={(0, "#filename-alt"): ""})
    assert validate_output(fix("attr", **attr("#filename-alt", set={"alt": ""})), ctx) == []
    assert allowed_alt("should_be_decorative", "ignored") == ""
    assert allowed_alt("not_descriptive", "  A lake ") == "A lake"
    assert allowed_alt("not_descriptive", None) is None


# ---- CSS ----------------------------------------------------------------------------------


def test_css_rules() -> None:
    ctx = context(
        snap("#nav-home", '<a id="nav-home" href="#home">Home</a>'),
        snap("#nav-about", '<a id="nav-about" href="#about">About</a>'),
        types=("css",),
    )
    good = "#nav-home:focus-visible, #nav-about:focus-visible { outline: 3px solid #1a4fa0; }"
    assert validate_output(fix("css", css=good), ctx) == []
    assert "must target a selector" in errors_for(fix("css", css="nav a:focus{outline:auto}"), ctx)
    assert "hide content" in errors_for(fix("css", css="#nav-home{display:none}"), ctx)
    assert "hide content" in errors_for(fix("css", css="#nav-home{opacity:0}"), ctx)
    assert validate_output(fix("css", css="#nav-home{opacity:0.9}"), ctx) == []
    assert "plain rules" in errors_for(fix("css", css="@import 'x.css'; #nav-home{color:red}"), ctx)
    assert "complete" in errors_for(fix("css", css="#nav-home{color:red"), ctx)
    assert "too long" in errors_for(fix("css", css="#nav-home{color:red}" + " " * 900), ctx)


def test_css_parser() -> None:
    rules, errors = css_rules("/* c */ a , b:hover { color: red } c{x:y}")
    assert errors == []
    assert rules == [(["a", "b:hover"], " color: red "), (["c"], "x:y")]


def test_validation_runs_through_pydantic_context() -> None:
    ctx = context(snap("#email", EMAIL))
    data = {
        "fixes": [{"cluster_id": "c1", "patch_type": "html", "rationale": "r",
                   **html("#email", '<input id="email" aria-hidden="true">')}]
    }  # fmt: skip
    out = FixAuthorOutput.model_validate(data, context={"fix_context": ctx})
    assert out.fixes == [] and "aria-hidden" in out.invalid["c1"]  # dropped, not fatal
    assert FixAuthorOutput.model_validate(data).fixes  # no context: shape only
    unknown = {"fixes": [{**data["fixes"][0], "cluster_id": "c9"}]}
    with pytest.raises(ValidationError, match="unknown cluster ids"):
        FixAuthorOutput.model_validate(unknown, context={"fix_context": ctx})


def test_one_invalid_draft_keeps_the_others() -> None:
    ctx = context(snap("#email", EMAIL), snap("#name", '<input id="name">'))
    ctx.clusters["c2"] = ClusterFixContext(
        cluster_id="c2", patch_types=frozenset({"attr"}),
        snapshots={(0, "#name"): snap("#name", '<input id="name">')},
    )  # fmt: skip
    data = {"fixes": [
        {"cluster_id": "c1", "patch_type": "attr", "rationale": "r",
         **attr("#email", set={"aria-hidden": "true"})},
        {"cluster_id": "c2", "patch_type": "attr", "rationale": "r",
         **attr("#name", set={"aria-label": "Name"})},
    ]}  # fmt: skip
    out = FixAuthorOutput.model_validate(data, context={"fix_context": ctx})
    assert [d.cluster_id for d in out.fixes] == ["c2"]
    assert list(out.invalid) == ["c1"]
    retry = FixAuthorOutput.model_validate(
        {"fixes": [{"cluster_id": "c1", "patch_type": "attr", "rationale": "r",
                    **attr("#email", set={"aria-label": "Email"})}]},
        context={"fix_context": ctx},
    )  # fmt: skip
    out.merge_retry(retry)
    assert sorted(d.cluster_id for d in out.fixes) == ["c1", "c2"] and out.invalid == {}


# ---- proposals ----------------------------------------------------------------------------


def cluster(cid: str = "c1", sc: tuple[str, ...] = ("4.1.2",), ids: tuple[str, ...] = ()) -> Any:
    return IssueCluster(
        id=cid, title="t", root_cause="", evidence_ids=list(ids), source_agents=["axe"],
        wcag_sc=list(sc), impact="critical", confidence="violation", pages=["u"], page_count=1,
        selectors=[], origin="baseline",
    )  # fmt: skip


def test_build_proposal_takes_sc_and_before_from_code() -> None:
    ctx = context(snap("#email", EMAIL, context="Email"))
    draft = fix("html", **html("#email", '<label>E-mail address <input id="email"></label>'))
    proposal = build_proposal(draft.fixes[0], ctx.clusters["c1"], cluster(), attempt=2)
    assert proposal.id == "c1-a2"
    assert proposal.wcag_sc == ["4.1.2"]
    assert proposal.edits[0].before_html == EMAIL
    assert proposal.wording_review == ["E-mail address"]  # not on the page
    grounded = fix("html", **html("#email", '<label>Email <input id="email"></label>'))
    assert build_proposal(grounded.fixes[0], ctx.clusters["c1"], cluster(), 1).wording_review == []


def test_parse_fragment() -> None:
    frag = parse_fragment('<label>Email <input id="e"><br/></label> ')
    assert frag.top_level == 1 and not frag.stray_text
    assert [e.tag for e in frag.elements] == ["label", "input", "br"]
    assert frag.texts == ["Email"]


# ---- fixability ---------------------------------------------------------------------------


def ev(eid: str, source: str, kind: str, selectors: list[str], page: int = 0) -> EvidenceItem:
    return EvidenceItem(
        id=eid, source=source, page_index=page, page_url=f"u{page}", kind=kind,  # pyright: ignore[reportArgumentType]
        wcag_sc=[], confidence="violation", impact="serious", selectors=selectors,
        instances=len(selectors) or 1, detail="d",
    )  # fmt: skip


def test_check_for() -> None:
    assert check_for(ev("axe:p0:label", "axe", "label", [])) == "axe:label"
    assert check_for(ev("kb:p0:0", "keyboard", "invisible_focus", [])) == "keyboard:invisible_focus"
    assert check_for(ev("aria:p0:1", "aria", "unnamed_button", [])) == "aria:unnamed_button"
    assert check_for(ev("aria:p0:2", "aria", "placeholder_as_label", [])) == "placeholder"
    assert check_for(ev("aria:p0:j0", "aria", "ambiguous_link_text", [])) == "judgment"
    assert check_for(ev("vis:p0:0", "vision", "alt_not_descriptive", [])) == "vision"


def test_plan_routes_unfixable_without_ai() -> None:
    items = {
        e.id: e
        for e in [
            ev("kb:p0:0", "keyboard", "focus_trap", ["#dlg-yes"]),
            ev("axe:p0:image-alt", "axe", "image-alt", ["#no-alt"]),
            ev("axe:p0:blink", "axe", "blink", ["blink"]),
            ev("aria:p0:0", "aria", "no_main_landmark", []),
            ev("aria:p0:1", "aria", "aria_misuse", []),
        ]
    }
    trap = plan_cluster(cluster(ids=("kb:p0:0",)), items, alt_values={}, max_pages=2)
    assert trap.status == "needs_human" and trap.routed_without_ai
    assert "script" in (trap.reason or "")
    alt = plan_cluster(cluster(ids=("axe:p0:image-alt",)), items, alt_values={}, max_pages=2)
    assert alt.status == "needs_human" and ALT_NEEDS_VISION in (alt.reason or "")
    unknown = plan_cluster(cluster(ids=("axe:p0:blink",)), items, alt_values={}, max_pages=2)
    assert unknown.status == "not_attempted" and "blink" in (unknown.reason or "")
    covered = plan_cluster(cluster(ids=("aria:p0:0",)), items, alt_values={}, max_pages=2)
    assert covered.status == "not_attempted" and "landmark-one-main" in (covered.reason or "")
    nosel = plan_cluster(cluster(ids=("aria:p0:1",)), items, alt_values={}, max_pages=2)
    assert nosel.status == "needs_human" and NO_ELEMENT in (nosel.reason or "")


def test_kind_without_fix_merged_into_a_fixable_cluster_needs_a_human() -> None:
    """A merged-in finding with no automatic fix is left as it was, so a verified fix for the
    rest of the cluster must not make the whole issue read as verified (fixture 17)."""
    items = {
        e.id: e
        for e in [
            ev("axe:p0:label", "axe", "label", ["#veg"]),
            ev("axe:p0:label-title-only", "axe", "label-title-only", ["#guests"]),
        ]
    }
    plan = plan_cluster(cluster(ids=tuple(items)), items, alt_values={}, max_pages=2)
    assert plan.status == "pending"
    assert plan.kinds == ["label"] and plan.human_kinds == ["label-title-only"]
    assert [t.selector for t in plan.targets] == ["#veg"]
    assert plan.evidence_ids == ["axe:p0:label"]


def test_plan_fixable_cluster() -> None:
    items = {
        e.id: e
        for e in [
            ev("axe:p0:label", "axe", "label", ["#email"]),
            ev("aria:p0:4", "aria", "unnamed_form_control", ["#email"]),
            ev("kb:p0:0", "keyboard", "focus_trap", ["#dlg"]),
            ev("axe:p1:label", "axe", "label", ["#q"], page=1),
            ev("axe:p2:label", "axe", "label", ["#z"], page=2),
            ev("axe:p0:image-alt", "axe", "image-alt", ["#no-alt", "#other"]),
        ]
    }
    plan = plan_cluster(
        cluster(ids=tuple(items)), items, alt_values={(0, "#no-alt"): "Red kayak"}, max_pages=2
    )
    assert plan.status == "pending"
    assert plan.kinds == ["label", "unnamed_form_control", "image-alt"]
    assert plan.human_kinds == ["focus_trap"]
    assert plan.patch_types == ["html", "attr"]
    assert [(t.page_index, t.selector) for t in plan.targets] == [
        (0, "#email"), (1, "#q"), (0, "#no-alt"),
    ]  # fmt: skip
    assert "axe:p2:label" not in plan.evidence_ids  # beyond max_pages


def test_page_rules_are_shown_only_for_css_fixes() -> None:
    from janus.agents.fix_author import _snapshot_lines  # pyright: ignore[reportPrivateUsage]

    rule = StyleRule(selector="#onetrust-banner-sdk .more", declarations="color: #b0b0b0")
    s = snap("#cookie-more", '<a id="cookie-more" class="more">x</a>', style_rules=[rule])
    shown = "\n".join(_snapshot_lines(s, css=True))
    assert "page rules that set these styles" in shown
    assert "#onetrust-banner-sdk .more { color: #b0b0b0 }" in shown
    assert "page rules" not in "\n".join(_snapshot_lines(s))
