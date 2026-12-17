"""The report PDF is a tagged, navigable document (janus/tools/pdf.py + report_print.py).

Chromium writes the catalog, outline and structure tree as plain (uncompressed) objects, so a
small reader is enough: no PDF library. Checks: a structure tree with marked content, /Lang,
the document title shown in the title bar, an outline (bookmarks) equal to the headings, the
headings in reading order, and /Alt on every screenshot.
"""

from __future__ import annotations

import re
from html import unescape

import pytest

from janus.report_print import footer_template, print_html
from janus.tools.pdf import PdfRenderError, html_to_pdf
from tests.test_report_print import meta, report_with_shots

pytestmark = pytest.mark.browser

_OBJ = re.compile(rb"(\d+) 0 obj\s*(.*?)endobj", re.S)
_REF = rb"(\d+) 0 R"


def objects(pdf: bytes) -> dict[int, bytes]:
    return {int(m.group(1)): m.group(2) for m in _OBJ.finditer(pdf)}


def ref(obj: bytes, key: str) -> int | None:
    m = re.search(rb"/" + key.encode() + rb"\s+" + _REF, obj)
    return int(m.group(1)) if m else None


def _literal(raw: bytes, start: int) -> bytes:
    """A (...) string from `start` (the opening paren); balanced parens may be unescaped."""
    out, depth, i = bytearray(), 0, start
    escapes = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"(": b"(", b")": b")", b"\\": b"\\"}
    while i < len(raw):
        c = raw[i : i + 1]
        if c == b"\\":
            nxt = raw[i + 1 : i + 2]
            if nxt in escapes:
                out += escapes[nxt]
                i += 2
                continue
            octal = re.match(rb"[0-7]{1,3}", raw[i + 1 : i + 4])
            if octal:
                out.append(int(octal.group(0), 8))
                i += 1 + len(octal.group(0))
                continue
            i += 2
            continue
        if c == b"(":
            depth += 1
            if depth > 1:
                out += c
        elif c == b")":
            depth -= 1
            if depth == 0:
                return bytes(out)
            out += c
        else:
            out += c
        i += 1
    raise ValueError("unterminated string")


def string(obj: bytes, key: str) -> str | None:
    m = re.search(rb"/" + key.encode() + rb"\s*([(<])", obj)
    if m is None:
        return None
    if m.group(1) == b"(":
        data = _literal(obj, m.start(1))
    else:
        end = obj.index(b">", m.start(1))
        data = bytes.fromhex(obj[m.start(1) + 1 : end].decode())
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be")
    return data.decode("latin-1")


def kids(obj: bytes) -> list[int]:
    """Struct element children (/K: one ref, or an array of refs, MCIDs and dicts)."""
    m = re.search(rb"/K\s+(\[.*?\]|\d+ 0 R|\d+)", obj, re.S)
    if m is None:
        return []
    value = re.sub(rb"<<.*?>>", b"", m.group(1), flags=re.S)  # OBJR dicts
    return [int(r) for r in re.findall(_REF, value)]


def struct_roles(objs: dict[int, bytes], root: int) -> list[tuple[str, int]]:
    """(role, object number) of every structure element, depth first (reading order)."""
    out: list[tuple[str, int]] = []

    def walk(n: int) -> None:
        obj = objs[n]
        m = re.search(rb"/S\s*/(\w+)", obj)
        if m:
            out.append((m.group(1).decode(), n))
        for k in kids(obj):
            walk(k)

    for k in kids(objs[root]):
        walk(k)
    return out


def outline_titles(objs: dict[int, bytes], first: int | None) -> list[str]:
    titles: list[str] = []
    node = first
    while node is not None:
        obj = objs[node]
        titles.append(string(obj, "Title") or "")
        titles += outline_titles(objs, ref(obj, "First"))
        node = ref(obj, "Next")
    return titles


def headings(html: str) -> list[tuple[int, str]]:
    return [
        (int(level), unescape(re.sub(r"<[^>]+>", "", text)))
        for level, text in re.findall(r"<h([1-6])[^>]*>(.*?)</h\1>", html, re.S)
    ]


@pytest.fixture(scope="module")
async def rendered() -> tuple[str, bytes, list[str]]:
    report, shots = report_with_shots()
    html = print_html(report, meta(), shots)
    result = await html_to_pdf(html, footer_html=footer_template(meta()), timeout_s=60)
    return html, result.pdf, result.blocked_requests


async def test_pdf_is_tagged_with_language_and_title(
    rendered: tuple[str, bytes, list[str]],
) -> None:
    html, pdf, blocked = rendered
    assert pdf.startswith(b"%PDF-") and blocked == []
    objs = objects(pdf)
    catalog = next(o for o in objs.values() if re.search(rb"/Type\s*/Catalog", o))
    assert ref(catalog, "StructTreeRoot") is not None
    assert re.search(rb"/MarkInfo\s*<<[^>]*/Marked\s+true", catalog)
    assert string(catalog, "Lang") == "en"
    assert re.search(rb"/DisplayDocTitle\s+true", catalog)
    title = unescape(re.search(r"<title>(.*?)</title>", html).group(1))  # type: ignore[union-attr]
    info = next(o for o in objs.values() if b"/Producer" in o or b"/Creator" in o)
    assert (
        string(info, "Title")
        == title
        == "Inspector's file, shop.example.gov, Case No. JNS-26-1A2B3C4D"
    )


async def test_outline_is_the_headings(rendered: tuple[str, bytes, list[str]]) -> None:
    html, pdf, _ = rendered
    objs = objects(pdf)
    catalog = next(o for o in objs.values() if re.search(rb"/Type\s*/Catalog", o))
    root = ref(catalog, "Outlines")
    assert root is not None
    titles = outline_titles(objs, ref(objs[root], "First"))
    assert titles == [text for _, text in headings(html)]
    assert "Certificate of Occupancy" in titles
    assert "§4 What automated testing cannot tell you" in titles


async def test_reading_order_and_alt_text(rendered: tuple[str, bytes, list[str]]) -> None:
    html, pdf, _ = rendered
    objs = objects(pdf)
    catalog = next(o for o in objs.values() if re.search(rb"/Type\s*/Catalog", o))
    tree = ref(catalog, "StructTreeRoot")
    assert tree is not None
    roles = struct_roles(objs, tree)
    heading_roles = [r for r, _ in roles if re.fullmatch(r"H[1-6]", r)]
    assert heading_roles == [f"H{level}" for level, _ in headings(html)]
    figures = [string(objs[n], "Alt") for r, n in roles if r == "Figure"]
    alts = [unescape(a) for a in re.findall(r'<img [^>]*alt="([^"]+)"', html)]
    assert figures == alts and len(alts) == 2
    assert {"L", "LI", "P", "Link"} <= {r for r, _ in roles}


async def test_outside_requests_are_refused() -> None:
    html = (
        '<!DOCTYPE html><html lang="en"><head><title>t</title>'
        '<link rel="stylesheet" href="https://example.com/a.css"></head>'
        '<body><h1>Hi</h1><img alt="x" src="http://93.184.215.14/x.png"></body></html>'
    )
    result = await html_to_pdf(html, footer_html="<span></span>", timeout_s=60)
    assert result.pdf.startswith(b"%PDF-")
    assert len(result.blocked_requests) == 2
    assert any("example.com" in u for u in result.blocked_requests)


async def test_timeout_is_an_error() -> None:
    with pytest.raises(PdfRenderError, match="timed out"):
        await html_to_pdf("<p>x</p>", footer_html="<span></span>", timeout_s=0.001)
