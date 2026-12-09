"""Fix Author rules, enforced by code (SPEC §6 agent 7).

`validate_output` runs as the `FixAuthorOutput` validator, so a broken rule triggers the usual
retry-once with the error text in the prompt. The rules:

- target only (page, selector) pairs the model was shown, and only patch types allowed for the
  issue kinds; an html edit only replaces an element it saw in full (a simple selector such as
  `div.content` that names exactly one shown element is mapped to that element's selector)
- an html edit is exactly one element (labels: wrap the input, or use aria-labelledby)
- never hide a problem: no added aria-hidden, role=presentation/none, hidden, inert,
  tabindex=-1 on controls, hiding CSS; no removed images or controls
- native HTML over ARIA: no added role that has a native element
- minimal diffs: changed characters and CSS length are capped
- no invented alt text: alt / aria-label on images must be the Vision Inspector's text
- safe output: no added script/style/iframe…, event handlers or javascript: URLs; CSS is plain
  rules only
Counts are compared with the before-HTML, so markup that was already there is not a violation.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser

from janus.agents.fixability import ClusterFixContext, FixContext
from janus.models.agents import IssueCluster
from janus.models.remediation import (
    AttrEdit,
    FixAuthorOutput,
    FixDraft,
    FixProposal,
    HtmlEdit,
    PatchEdit,
)

VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }  # fmt: skip
)
DANGEROUS_TAGS = frozenset(
    {"script", "style", "iframe", "object", "embed", "base", "meta", "link", "frame", "template"}
)
CONTENT_TAGS = frozenset(
    {
        "a",
        "button",
        "input",
        "select",
        "textarea",
        "img",
        "svg",
        "video",
        "audio",
        "iframe",
        "canvas",
        "object",
        "area",
    }  # fmt: skip
)
INTERACTIVE_TAGS = frozenset({"a", "button", "input", "select", "textarea", "summary"})
IMAGE_TAGS = frozenset({"img", "area"})

NATIVE_ROLES: dict[str, str] = {
    "button": "<button>",
    "link": "<a href>",
    "checkbox": '<input type="checkbox">',
    "radio": '<input type="radio">',
    "textbox": "<input> or <textarea>",
    "searchbox": '<input type="search">',
    "slider": '<input type="range">',
    "spinbutton": '<input type="number">',
    "heading": "<h1>-<h6>",
    "list": "<ul> or <ol>",
    "listitem": "<li>",
    "main": "<main>",
    "navigation": "<nav>",
    "banner": "<header>",
    "contentinfo": "<footer>",
    "complementary": "<aside>",
    "article": "<article>",
    "form": "<form>",
    "table": "<table>",
    "img": "<img alt>",
    "separator": "<hr>",
    "dialog": "<dialog>",
}
HIDING_CSS: dict[str, re.Pattern[str]] = {
    "display:none": re.compile(r"display\s*:\s*none", re.I),
    "visibility:hidden": re.compile(r"visibility\s*:\s*(hidden|collapse)", re.I),
    "opacity:0": re.compile(r"opacity\s*:\s*0*(\.0+)?\s*(;|!|$)", re.I),
    "clip": re.compile(r"(?<![-\w])clip(-path)?\s*:", re.I),
    "font-size:0": re.compile(r"font-size\s*:\s*0+(\.0+)?(px|em|rem|%)?\s*(;|!|$)", re.I),
    "color:transparent": re.compile(r"(?<![-\w])color\s*:\s*transparent", re.I),
}
_ATTR_NAME = re.compile(r"^[a-zA-Z_:][-a-zA-Z0-9_:.]*$")
_PSEUDO_TAIL = re.compile(r"(::?[a-zA-Z-]+(\([^)]*\))?)+$")
LABEL_HINT = (
    'to label a control, turn the visible text beside it into <label for="id"> (an html edit '
    "of that text element), point aria-labelledby at it, or wrap the control in a <label> only "
    "when no visible text is beside it; never insert a sibling element"
)
ARIA_LABEL_HAS_TEXT = (
    "aria-label repeats text already shown beside the control ({text!r} in {source}); "
    + LABEL_HINT
    + "; keep aria-label for controls with no visible text"
)
DUPLICATE_LABEL = (
    "the label repeats visible text that stays on the page ({text!r} in {source}), so it would "
    'show twice; turn {source} into <label for="id"> instead of wrapping the control'
)


# ---- HTML fragment parsing (stdlib) -----------------------------------------------------


@dataclass
class Element:
    tag: str
    attrs: dict[str, str]
    depth: int


@dataclass
class Fragment:
    elements: list[Element] = field(default_factory=list[Element])
    top_level: int = 0
    stray_text: bool = False
    texts: list[str] = field(default_factory=list[str])


class _FragmentParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.frag = Fragment()
        self._depth = 0

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], *, closes: bool) -> None:
        if self._depth == 0:
            self.frag.top_level += 1
        self.frag.elements.append(
            Element(
                tag=tag.lower(), attrs={k.lower(): v or "" for k, v in attrs}, depth=self._depth
            )
        )
        if not closes and tag.lower() not in VOID_TAGS:
            self._depth += 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closes=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closes=True)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() not in VOID_TAGS:
            self._depth = max(0, self._depth - 1)

    def handle_data(self, data: str) -> None:
        if not data.strip():
            return
        if self._depth == 0:
            self.frag.stray_text = True
        self.frag.texts.append(" ".join(data.split()))


def parse_fragment(html: str) -> Fragment:
    parser = _FragmentParser()
    parser.feed(html)
    parser.close()
    return parser.frag


def _roles(el: Element) -> list[str]:
    return el.attrs.get("role", "").lower().split()


def _is_interactive(el: Element) -> bool:
    if el.tag == "a":
        return "href" in el.attrs
    return el.tag in INTERACTIVE_TAGS or bool(set(_roles(el)) & {"button", "link", "checkbox"})


def _is_image(el: Element) -> bool:
    return (
        el.tag in IMAGE_TAGS
        or (el.tag == "input" and el.attrs.get("type", "").lower() == "image")
        or "img" in _roles(el)
    )


def hiding_features(elements: list[Element]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for el in elements:
        a = el.attrs
        if a.get("aria-hidden", "").strip().lower() == "true":
            counts["aria-hidden=true"] += 1
        if set(_roles(el)) & {"presentation", "none"}:
            counts["role=presentation/none"] += 1
        for flag in ("hidden", "inert"):
            if flag in a:
                counts[flag] += 1
        if a.get("tabindex", "").strip() == "-1" and _is_interactive(el):
            counts["tabindex=-1 on a control"] += 1
        style = a.get("style", "")
        for name, rx in HIDING_CSS.items():
            if rx.search(style):
                counts[f"style {name}"] += 1
    return counts


def content_counts(elements: list[Element]) -> Counter[str]:
    return Counter(
        "a[href]" if el.tag == "a" else el.tag
        for el in elements
        if el.tag in CONTENT_TAGS and (el.tag != "a" or "href" in el.attrs)
    )


def added_native_roles(before: list[Element], after: list[Element]) -> list[str]:
    def count(elements: list[Element]) -> Counter[str]:
        return Counter(
            r
            for el in elements
            for r in _roles(el)
            if r in NATIVE_ROLES and not (r == "img" and el.tag == "svg")
        )

    return sorted((count(after) - count(before)).keys())


def changed_chars(before: str, after: str) -> int:
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    return sum(
        max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in matcher.get_opcodes() if op != "equal"
    )


# ---- rule checks ------------------------------------------------------------------------


def _safety(before: list[Element], after: list[Element]) -> list[str]:
    errors: list[str] = []
    tags = Counter(e.tag for e in after if e.tag in DANGEROUS_TAGS) - Counter(
        e.tag for e in before if e.tag in DANGEROUS_TAGS
    )
    if tags:
        errors.append(f"must not add <{'>, <'.join(sorted(tags))}>")

    def handlers(elements: list[Element]) -> Counter[tuple[str, str]]:
        return Counter((k, v) for e in elements for k, v in e.attrs.items() if k.startswith("on"))

    added = handlers(after) - handlers(before)
    if added:
        errors.append(
            f"must not add event handler attributes ({', '.join(sorted(k for k, _ in added))})"
        )

    def js_urls(elements: list[Element]) -> int:
        return sum(
            v.strip().lower().startswith("javascript:") for e in elements for v in e.attrs.values()
        )

    if js_urls(after) > js_urls(before):
        errors.append("must not add javascript: URLs")
    return errors


def _no_hiding(before: list[Element], after: list[Element]) -> list[str]:
    errors: list[str] = []
    added = hiding_features(after) - hiding_features(before)
    if added:
        errors.append(
            f"must not hide content to make a check pass (adds {', '.join(sorted(added))})"
        )
    removed = content_counts(before) - content_counts(after)
    if removed:
        errors.append(f"must not remove images or controls (removes {', '.join(sorted(removed))})")
    roles = added_native_roles(before, after)
    if roles:
        errors.append(
            "use native HTML instead of ARIA roles: "
            + "; ".join(f"role={r} -> {NATIVE_ROLES[r]}" for r in roles)
        )
    return errors


def _alt_values(
    before: list[Element],
    after: list[Element],
    ctx: ClusterFixContext,
    page: int,
    selector: str,
) -> list[str]:
    """Alt text / image names that changed must be exactly the Vision Inspector's text."""
    exact = ctx.alt_values.get((page, selector))
    allowed = (
        {exact} if exact is not None else {v for (p, _), v in ctx.alt_values.items() if p == page}
    )
    before_images = [e for e in before if _is_image(e)]
    errors: list[str] = []
    for n, el in enumerate(e for e in after if _is_image(e)):
        prior = before_images[n].attrs if n < len(before_images) else {}
        for attr in ("alt", "aria-label"):
            value = el.attrs.get(attr)
            if value is None:
                if attr == "alt" and "alt" in prior and el.tag in IMAGE_TAGS:
                    errors.append("must not remove an image's alt attribute")
                continue
            if value == prior.get(attr):
                continue
            if value.strip() not in allowed:
                errors.append(
                    f'{attr}="{value[:60]}" was not written by the Vision Inspector; alt text '
                    "may only use its description of an image it has seen"
                    + (f' (use exactly "{exact}")' if exact is not None else "")
                )
    return errors


def _check_html_edit(edit: HtmlEdit, ctx: ClusterFixContext, max_diff: int) -> list[str]:
    snap = ctx.snapshots[(edit.page_index, edit.selector)]
    if not snap.complete:
        return [
            f"{edit.selector} was shown only as its opening tag; use an attr edit instead of "
            "replacing it"
        ]
    after = parse_fragment(edit.after_html)
    if after.top_level != 1 or after.stray_text:
        return [f"after_html for {edit.selector} must be exactly one element; {LABEL_HINT}"]
    before = parse_fragment(snap.outer_html)
    errors = _safety(before.elements, after.elements) + _no_hiding(before.elements, after.elements)
    errors += _alt_values(before.elements, after.elements, ctx, edit.page_index, edit.selector)
    changed = changed_chars(snap.outer_html, edit.after_html)
    if changed > max_diff:
        errors.append(
            f"diff for {edit.selector} too large ({changed} changed characters, max {max_diff}); "
            "make a minimal change"
        )
    return errors


def apply_attr_edit(opening: Element, edit: AttrEdit) -> Element:
    attrs = {k: v for k, v in opening.attrs.items() if k not in {r.lower() for r in edit.remove}}
    attrs |= {k.lower(): v for k, v in edit.set.items()}
    return Element(tag=opening.tag, attrs=attrs, depth=0)


def _check_attr_edit(edit: AttrEdit, ctx: ClusterFixContext, max_diff: int) -> list[str]:
    snap = ctx.snapshots[(edit.page_index, edit.selector)]
    if not edit.set and not edit.remove:
        return [f"attr edit for {edit.selector} changes nothing"]
    bad = [n for n in [*edit.set, *edit.remove] if not _ATTR_NAME.match(n)]
    if bad:
        return [f"invalid attribute names: {bad}"]
    parsed = parse_fragment(snap.outer_html).elements
    if not parsed:
        return [f"{edit.selector} has no element to edit"]
    before = [parsed[0]]
    after = [apply_attr_edit(parsed[0], edit)]
    errors = _safety(before, after) + _no_hiding(before, after)
    errors += _alt_values(before, after, ctx, edit.page_index, edit.selector)
    size = sum(len(k) + len(v) for k, v in edit.set.items())
    if size > max_diff:
        errors.append(f"attribute values too long ({size} characters, max {max_diff})")
    return errors


def css_rules(css: str) -> tuple[list[tuple[list[str], str]], list[str]]:
    """Parse plain CSS rules: ([(selectors, declarations)], errors)."""
    text = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    errors: list[str] = []
    if re.search(r"@|url\(|expression\(|\\|<", text, re.I):
        errors.append("CSS may contain only plain rules (no @-rules, url(), escapes or markup)")
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", text)
    if re.sub(r"[^{}]+\{[^{}]*\}", "", text).strip() or not rules:
        errors.append("CSS must be one or more complete `selector { declarations }` rules")
    return [([s.strip() for s in sel.split(",")], decl) for sel, decl in rules], errors


def _check_css(css: str, ctx: ClusterFixContext, max_css: int) -> list[str]:
    if len(css) > max_css:
        return [f"CSS too long ({len(css)} characters, max {max_css}); make a minimal change"]
    rules, errors = css_rules(css)
    shown = {selector for (_, selector) in ctx.snapshots}
    # the page rules that set an element's styles, which a fix may change instead
    page_rules = {
        part.strip()
        for snap in ctx.snapshots.values()
        for rule in snap.style_rules
        for part in rule.selector.split(",")
    }
    shown |= {_PSEUDO_TAIL.sub("", r).strip() for r in page_rules}
    for selectors, declarations in rules:
        for selector in selectors:
            base = _PSEUDO_TAIL.sub("", selector).strip()
            if selector not in page_rules and base not in shown:
                errors.append(
                    f"CSS selector {selector!r} must target a selector you were shown "
                    "(optionally with a pseudo-class such as :focus-visible)"
                    + (" or a page rule listed for it" if page_rules else "")
                )
        hidden = [name for name, rx in HIDING_CSS.items() if rx.search(declarations)]
        if hidden:
            errors.append(f"must not hide content to make a check pass (CSS {', '.join(hidden)})")
    return errors


def _check_draft(draft: FixDraft, ctx: ClusterFixContext, limits: FixContext) -> list[str]:
    if draft.patch_type not in ctx.patch_types:
        return [
            f"patch_type {draft.patch_type!r} not allowed for this issue; use one of "
            f"{sorted(ctx.patch_types)}"
        ]
    shape = {
        # an html fix may also set attributes (e.g. an id for a new <label for>)
        "html": bool(draft.html_edits) and not draft.css,
        "attr": bool(draft.attr_edits) and not draft.html_edits and not draft.css,
        "css": bool(draft.css and draft.css.strip()) and not draft.html_edits
        and not draft.attr_edits,
    }  # fmt: skip
    if not shape[draft.patch_type]:
        return [f"a {draft.patch_type} fix must fill only the {draft.patch_type} field(s)"]
    errors: list[str] = []
    edits: list[HtmlEdit | AttrEdit] = [*draft.html_edits, *draft.attr_edits]
    seen: set[tuple[int, str]] = set()
    for edit in edits:
        key = (edit.page_index, edit.selector)
        snap = ctx.snapshots.get(key)
        if snap is None:
            errors.append(f"selector {edit.selector!r} on page {edit.page_index} was not shown")
            continue
        if not snap.patchable:
            errors.append(f"selector {edit.selector!r} matches {snap.matches} elements, not 1")
            continue
        if key in seen:
            errors.append(f"selector {edit.selector!r} is edited twice")
            continue
        seen.add(key)
        if isinstance(edit, HtmlEdit):
            errors += _check_html_edit(edit, ctx, limits.max_diff_chars)
        else:
            errors += _check_attr_edit(edit, ctx, limits.max_diff_chars)
    if draft.patch_type == "css" and draft.css:
        errors += _check_css(draft.css, ctx, limits.max_css_chars)
    return errors + _duplicate_labels(draft, ctx, seen) + _aria_label_has_text(draft, ctx)


def label_key(text: str) -> str:
    """Same normalisation as the Verifier's `labelKey`: case, spaces, trailing ':' or '*'."""
    return " ".join(text.split()).lower().rstrip(" :*")


def _duplicate_labels(
    draft: FixDraft, ctx: ClusterFixContext, edited: set[tuple[int, str]]
) -> list[str]:
    """A control wrapped in a <label> whose new text repeats visible text left beside it."""
    errors: list[str] = []
    for edit in draft.html_edits:
        snap = ctx.snapshots.get((edit.page_index, edit.selector))
        if snap is None or not snap.label_sources:
            continue
        after = parse_fragment(edit.after_html)
        if not any(e.tag == "label" for e in after.elements):
            continue
        added = Counter(label_key(t) for t in after.texts) - Counter(
            label_key(t) for t in parse_fragment(snap.outer_html).texts
        )
        for src in snap.label_sources:
            if (edit.page_index, src.selector) not in edited and added[label_key(src.text)]:
                errors.append(DUPLICATE_LABEL.format(text=src.text, source=src.selector))
    return errors


def _aria_label_has_text(draft: FixDraft, ctx: ClusterFixContext) -> list[str]:
    """aria-label on a form control that copies text already visible beside it: that text
    should become the control's <label for>. Only text that is shown on the page counts (never
    placeholder or title), and only when the aria-label contains it, so an aria-label beside
    unrelated help text, or on a control with no visible text, is still allowed."""
    errors: list[str] = []
    for edit in draft.attr_edits:
        name = next((v for k, v in edit.set.items() if k.lower() == "aria-label"), None)
        snap = ctx.snapshots.get((edit.page_index, edit.selector))
        if name is None or snap is None or not snap.label_sources:
            continue
        for src in snap.label_sources:
            key = label_key(src.text)
            if key and key in label_key(name):
                errors.append(ARIA_LABEL_HAS_TEXT.format(text=src.text, source=src.selector))
                break
    return errors


_SIMPLE_SELECTOR = re.compile(r"^(?P<tag>[a-zA-Z][\w-]*)?(?P<rest>(?:[#.][\w-]+)*)$")


def _selector_parts(selector: str) -> tuple[str | None, list[str], list[str]] | None:
    """(tag, ids, classes) of a simple compound selector like `div.content`, else None."""
    m = _SIMPLE_SELECTOR.match(selector.strip())
    if m is None or not (m["tag"] or m["rest"]):
        return None
    parts = re.findall(r"([#.])([\w-]+)", m["rest"])
    return (
        m["tag"].lower() if m["tag"] else None,
        [name for sign, name in parts if sign == "#"],
        [name for sign, name in parts if sign == "."],
    )


def _names_element(selector: str, opening_html: str) -> bool:
    parts = _selector_parts(selector)
    elements = parse_fragment(opening_html).elements
    if parts is None or not elements:
        return False
    tag, ids, classes = parts
    el = elements[0]
    return (
        (tag is None or el.tag == tag)
        and all(el.attrs.get("id") == i for i in ids)
        and set(classes) <= set(el.attrs.get("class", "").split())
    )


def alias_selectors(draft: FixDraft, ctx: ClusterFixContext) -> None:
    """Map an edit's selector to the shown one when it is a simple selector (tag, #id, .class)
    that names exactly one element shown on that page, e.g. `div.content` for a `div` axe
    reported. Models tend to "improve" a bare selector; the edit is applied at the shown
    selector, which identifies the element the model saw."""
    for edit in [*draft.html_edits, *draft.attr_edits]:
        if (edit.page_index, edit.selector) in ctx.snapshots:
            continue
        named = [
            selector
            for (page, selector), snap in ctx.snapshots.items()
            if page == edit.page_index
            and snap.patchable
            and _names_element(edit.selector, snap.outer_html)
        ]
        if len(named) == 1:
            edit.selector = named[0]


def split_errors(
    output: FixAuthorOutput, ctx: FixContext
) -> tuple[list[str], dict[str, list[str]]]:
    """(errors in the output as a whole, rule errors per draft's cluster id)."""
    whole: list[str] = []
    ids = [d.cluster_id for d in output.fixes] + [c.cluster_id for c in output.cannot_fix]
    unknown = sorted({i for i in ids if i not in ctx.clusters})
    if unknown:
        whole.append(f"unknown cluster ids (fix only the issues given): {unknown}")
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        whole.append(f"give at most one fix or cannot_fix per issue: {dupes}")
    per_draft: dict[str, list[str]] = {}
    for draft in output.fixes:
        cluster = ctx.clusters.get(draft.cluster_id)
        if cluster is not None:
            alias_selectors(draft, cluster)
            errors = _check_draft(draft, cluster, ctx)
            if errors:
                per_draft[draft.cluster_id] = [f"[{draft.cluster_id}] {e}" for e in errors]
    return whole, per_draft


def validate_output(output: FixAuthorOutput, ctx: FixContext) -> list[str]:
    whole, per_draft = split_errors(output, ctx)
    return whole + [e for errors in per_draft.values() for e in errors]


# ---- building proposals (code) ----------------------------------------------------------


def _norm(text: str) -> str:
    return " ".join(text.split()).lower()


def new_wording(draft: FixDraft, ctx: ClusterFixContext) -> list[str]:
    """Accessible-name text a fix introduces that appears nowhere in what it was shown."""
    notes: list[str] = []
    for edit in draft.html_edits:
        snap = ctx.snapshots[(edit.page_index, edit.selector)]
        known = _norm(snap.outer_html + " " + snap.context_text)
        after = parse_fragment(edit.after_html)
        names = after.texts + [
            v for e in after.elements for k, v in e.attrs.items() if k in ("aria-label", "title")
        ]
        notes += [n for n in names if _norm(n) and _norm(n) not in known]
    for edit in draft.attr_edits:
        snap = ctx.snapshots[(edit.page_index, edit.selector)]
        known = _norm(snap.outer_html + " " + snap.context_text)
        notes += [
            v
            for k, v in edit.set.items()
            if k.lower() in ("aria-label", "title") and _norm(v) and _norm(v) not in known
        ]
    return list(dict.fromkeys(notes))


def build_proposal(
    draft: FixDraft, ctx: ClusterFixContext, cluster: IssueCluster, attempt: int
) -> FixProposal:
    edits = [
        PatchEdit(
            page_index=e.page_index,
            selector=e.selector,
            kind="html",
            before_html=ctx.snapshots[(e.page_index, e.selector)].outer_html,
            after_html=e.after_html,
        )
        for e in draft.html_edits
    ] + [
        PatchEdit(
            page_index=e.page_index,
            selector=e.selector,
            kind="attr",
            before_html=ctx.snapshots[(e.page_index, e.selector)].outer_html,
            set=dict(e.set),
            remove=list(e.remove),
        )
        for e in draft.attr_edits
    ]
    return FixProposal(
        id=f"{cluster.id}-a{attempt}",
        cluster_id=cluster.id,
        attempt=attempt,
        patch_type=draft.patch_type,
        edits=edits,
        css=draft.css.strip() if draft.patch_type == "css" and draft.css else None,
        rationale=draft.rationale,
        wcag_sc=list(cluster.wcag_sc),
        wording_review=new_wording(draft, ctx),
    )
