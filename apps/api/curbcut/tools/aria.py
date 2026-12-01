"""aria_snapshot: capture Playwright's accessibility snapshot, parse it, run structural checks.

Only deterministic structure checks live here. Judging whether names are *meaningful* is the
Screen Reader Simulator agent's job (Milestone 2).
"""

from __future__ import annotations

import json
import re
import string
from collections import Counter
from typing import Any, cast

import yaml
from playwright.async_api import Page

from curbcut.core.config import Settings
from curbcut.models.aria import AriaIssue, AriaNode, AriaSnapshotResult, Heading, Landmark

_LINE = re.compile(
    r"^(?P<role>[a-zA-Z][\w-]*)"
    r'(?:\s+"(?P<name>(?:[^"\\]|\\.)*)")?'
    r"(?P<attrs>(?:\s*\[[^\]]*\])*)\s*$"
)
_ATTR = re.compile(r"\[([^\]=]+)(?:=([^\]]*))?\]")

LANDMARK_ROLES = frozenset(
    {"banner", "navigation", "main", "contentinfo", "complementary", "region", "search", "form"}
)
FORM_CONTROL_ROLES = frozenset(
    {
        "textbox",
        "combobox",
        "listbox",
        "checkbox",
        "radio",
        "slider",
        "spinbutton",
        "switch",
        "searchbox",
    }
)


def _parse_line(line: str) -> tuple[str, str | None, dict[str, str]]:
    match = _LINE.match(line.strip())
    if not match:
        return ("text", line.strip(), {})
    name_raw = match.group("name")
    name = json.loads(f'"{name_raw}"') if name_raw is not None else None
    attrs = {k.strip(): (v or "").strip() for k, v in _ATTR.findall(match.group("attrs") or "")}
    return (match.group("role"), name, attrs)


def _parse_items(items: list[Any]) -> list[AriaNode]:
    nodes: list[AriaNode] = []
    for item in items:
        if isinstance(item, str):
            role, name, attrs = _parse_line(item)
            nodes.append(AriaNode(role=role, name=name, attrs=attrs))
            continue
        if not isinstance(item, dict):
            continue
        for key, value in cast(dict[str, Any], item).items():
            if key.startswith("/"):
                continue  # properties are attached to the parent below
            role, name, attrs = _parse_line(key)
            children: list[AriaNode] = []
            props: dict[str, str] = {}
            text: str | None = None
            if isinstance(value, list):
                for child in cast(list[Any], value):
                    if isinstance(child, dict):
                        for ck, cv in cast(dict[str, Any], child).items():
                            if ck.startswith("/"):
                                props[ck[1:]] = str(cv)
                children = _parse_items(cast(list[Any], value))
            elif value is not None:
                text = str(value)
            if role == "text" and name is None:
                name, text = text, None
            nodes.append(
                AriaNode(
                    role=role, name=name, attrs=attrs, props=props, text=text, children=children
                )
            )
    return nodes


def parse_aria_snapshot(raw: str) -> list[AriaNode]:
    """Parse Playwright's YAML aria snapshot. BaseLoader keeps every scalar a string."""
    data = yaml.load(raw, Loader=yaml.BaseLoader)  # noqa: S506 (BaseLoader builds no objects)
    if not isinstance(data, list):
        return []
    return _parse_items(cast(list[Any], data))


def _walk(nodes: list[AriaNode]) -> list[AriaNode]:
    out: list[AriaNode] = []
    for node in nodes:
        out.append(node)
        out.extend(_walk(node.children))
    return out


def _normalize(text: str) -> str:
    return " ".join(text.lower().strip(string.punctuation + " ").split())


def analyze(
    tree: list[AriaNode], *, settings: Settings
) -> tuple[list[Heading], list[Landmark], list[AriaIssue]]:
    flat = _walk(tree)
    headings = [
        Heading(level=int(n.attrs["level"]), name=n.name or "")
        for n in flat
        if n.role == "heading" and n.attrs.get("level", "").isdigit()
    ]
    landmarks = [Landmark(role=n.role, name=n.name) for n in flat if n.role in LANDMARK_ROLES]
    issues: list[AriaIssue] = []

    previous: int | None = None
    for h in headings:
        if previous is not None and h.level > previous + 1:
            issues.append(
                AriaIssue(
                    kind="skipped_heading_level",
                    name=h.name,
                    wcag_sc=[],
                    confidence="best_practice",
                    detail=f"Heading level jumps from h{previous} to h{h.level}.",
                )
            )
        previous = h.level
    h1_count = sum(1 for h in headings if h.level == 1)
    if h1_count == 0:
        issues.append(
            AriaIssue(
                kind="missing_h1",
                name=None,
                wcag_sc=[],
                confidence="best_practice",
                detail="The page has no level-1 heading.",
            )
        )
    elif h1_count > 1:
        issues.append(
            AriaIssue(
                kind="multiple_h1",
                name=None,
                wcag_sc=[],
                confidence="best_practice",
                detail=f"The page has {h1_count} level-1 headings.",
            )
        )

    if not any(lm.role == "main" for lm in landmarks):
        issues.append(
            AriaIssue(
                kind="no_main_landmark",
                name=None,
                wcag_sc=[],
                confidence="best_practice",
                detail="No main landmark; screen reader users cannot jump to the main content.",
            )
        )
    unnamed_roles = Counter(lm.role for lm in landmarks if not lm.name)
    for role, count in unnamed_roles.items():
        if count > 1:
            issues.append(
                AriaIssue(
                    kind="duplicate_landmark_unlabeled",
                    name=role,
                    wcag_sc=[],
                    confidence="best_practice",
                    detail=f"{count} '{role}' landmarks without labels to tell them apart.",
                )
            )

    generic = {_normalize(t) for t in settings.generic_link_texts}
    for node in flat:
        if node.role == "button" and not node.name and not node.text:
            issues.append(
                AriaIssue(
                    kind="unnamed_button",
                    name=None,
                    wcag_sc=["4.1.2"],
                    confidence="violation",
                    detail="Button has no accessible name.",
                )
            )
        elif node.role == "link" and not node.name:
            issues.append(
                AriaIssue(
                    kind="unnamed_link",
                    name=None,
                    wcag_sc=["2.4.4", "4.1.2"],
                    confidence="violation",
                    detail="Link has no accessible name.",
                )
            )
        elif node.role == "link" and node.name and _normalize(node.name) in generic:
            issues.append(
                AriaIssue(
                    kind="generic_link_text",
                    name=node.name,
                    wcag_sc=["2.4.4"],
                    confidence="candidate",
                    detail=f"Link text '{node.name}' does not describe its destination on its own.",
                )
            )
        elif node.role in FORM_CONTROL_ROLES and not node.name:
            issues.append(
                AriaIssue(
                    kind="unnamed_form_control",
                    name=node.role,
                    wcag_sc=["4.1.2"],
                    confidence="violation",
                    detail=f"A {node.role} has no accessible name.",
                )
            )
    return headings, landmarks, issues


async def aria_snapshot(page: Page, *, settings: Settings) -> AriaSnapshotResult:
    raw = await page.aria_snapshot(mode="default")
    tree = parse_aria_snapshot(raw)
    headings, landmarks, issues = analyze(tree, settings=settings)
    return AriaSnapshotResult(
        url=page.url, raw=raw, tree=tree, headings=headings, landmarks=landmarks, issues=issues
    )
