"""Image discovery and capture: fixture 04 + inline edge cases (browser tests need Chromium)."""

from __future__ import annotations

import io

import pytest
import pytest_asyncio
from PIL import Image
from playwright.async_api import Browser

from curbcut.core.config import Settings
from curbcut.models.vision import AltFlag, ImageCapture, ImageKind
from curbcut.tools.browser import open_page
from curbcut.tools.vision import alt_flags, capture_images, fit_png, screenshot_element

# ---- alt_flags (pure) ------------------------------------------------------------------


def _flags(
    settings: Settings,
    *,
    alt: str | None,
    name: str | None = None,
    kind: ImageKind = "img",
    decorative: bool = False,
    in_link: bool = False,
    control_has_text: bool = False,
) -> list[AltFlag]:
    return alt_flags(
        kind=kind,
        alt=alt,
        name=(alt or "") if name is None else name,
        decorative=decorative,
        in_link=in_link,
        control_has_text=control_has_text,
        settings=settings,
    )


@pytest.mark.parametrize(
    ("alt", "expected"),
    [
        (None, ["missing"]),
        ("IMG_2041.jpg", ["filename"]),
        ("DSC-0042", ["filename"]),
        ("hero.webp", ["filename"]),
        ("image", ["generic"]),
        ("Photo.", ["generic"]),
        ("Red two-person kayak on a pebble beach", []),
        ("Image of a red kayak", []),  # wordy, but not generic: the vision model judges it
    ],
)
def test_alt_flags(tool_settings: Settings, alt: str | None, expected: list[AltFlag]) -> None:
    assert _flags(tool_settings, alt=alt) == expected


def test_alt_flags_edge_cases(tool_settings: Settings) -> None:
    s = tool_settings
    assert _flags(s, alt="x" * (s.alt_max_chars + 1)) == ["too_long"]
    # aria-label gives a name even without alt
    assert _flags(s, alt=None, name="Company logo") == []
    # decorative is fine on its own, but not as the only content of a link
    assert _flags(s, alt="", decorative=True) == []
    assert _flags(s, alt="", decorative=True, in_link=True) == ["empty_but_linked"]
    assert _flags(s, alt="", decorative=True, in_link=True, control_has_text=True) == []
    # role=img / svg with no name at all
    assert _flags(s, alt=None, name="", kind="role_img") == ["missing"]


def _png(w: int, h: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (10, 20, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _size(png: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(png)) as img:
        return img.size


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((2000, 500), (768, 192)),  # downscaled
        ((100, 60), (100, 60)),  # untouched
        ((20, 20), (32, 32)),  # small icon upscaled
        ((16, 8), (64, 32)),  # upscaled, aspect kept
        ((2000, 10), (768, 32)),  # extreme ratio: downscaled then padded
    ],
)
def test_fit_png_bounds(size: tuple[int, int], expected: tuple[int, int]) -> None:
    original = _png(*size)
    png, w, h = fit_png(original, 768, 32)
    assert (w, h) == expected == _size(png)
    if size == expected:
        assert png == original


# ---- fixture 04 ------------------------------------------------------------------------


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def fixture04(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> ImageCapture:
    url = f"{fixture_base_url}/04-div-button-images.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        return await capture_images(session.page, settings=tool_settings, cap=3)


@pytest.mark.browser
async def test_lists_all_images_with_flags(fixture04: ImageCapture) -> None:
    by_sel = {i.selector: i for i in fixture04.images}
    assert list(by_sel) == ["#no-alt", "#filename-alt", "#generic-alt", "#decorative", "#good-alt"]
    assert by_sel["#no-alt"].alt is None and by_sel["#no-alt"].alt_flags == ["missing"]
    assert by_sel["#filename-alt"].alt_flags == ["filename"]
    assert by_sel["#generic-alt"].alt_flags == ["generic"]
    assert by_sel["#decorative"].decorative and by_sel["#decorative"].alt_flags == []
    assert by_sel["#good-alt"].alt_flags == []
    assert all(i.visible and i.kind == "img" for i in fixture04.images)
    assert by_sel["#no-alt"].src and by_sel["#no-alt"].src.endswith("img/kayak.svg")


@pytest.mark.browser
async def test_capture_respects_cap_and_priority(fixture04: ImageCapture) -> None:
    assert [c.info.selector for c in fixture04.captured] == [
        "#no-alt",
        "#filename-alt",
        "#generic-alt",
    ]
    # good alt (tier 1) before decorative (tier 2) in what was left out
    assert fixture04.not_captured == ["#good-alt", "#decorative"]
    for shot in fixture04.captured:
        with Image.open(io.BytesIO(shot.png)) as img:
            assert img.format == "PNG"
            assert img.size == (shot.width, shot.height)
            assert 100 <= shot.width <= 140 and 60 <= shot.height <= 100  # 120x80 CSS box


@pytest.mark.browser
async def test_png_excluded_from_serialisation(fixture04: ImageCapture) -> None:
    dumped = fixture04.model_dump()
    assert "png" not in dumped["captured"][0]


# ---- inline edge cases -----------------------------------------------------------------

# A valid 1x1 GIF.
GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

EDGE_HTML = """
<main><h1>x</h1>
<img id="hidden" src="{GIF}" alt="" style="display:none">
<img id="pixel" src="{GIF}" width="1" height="1">
<svg id="chart" role="img" aria-label="Sales by month" width="60" height="40">
  <rect width="60" height="40" fill="#336"/></svg>
<svg id="icon" width="20" height="20"><circle r="8" cx="10" cy="10"/></svg>
<div id="css-img" role="img" style="width:40px;height:40px;background:#c33"></div>
<a href="/home" id="logo-link"><img id="logo" alt="" src="{GIF}"
   width="40" height="40"></a>
<div aria-hidden="true"><img id="aria-hidden" alt="Shown to sighted users only" width="20"
   height="20" src="{GIF}"></div>
</main>
""".replace("{GIF}", GIF)


@pytest.mark.browser
async def test_edge_cases(browser: Browser, fixture_base_url: str, tool_settings: Settings) -> None:
    async with open_page(
        f"{fixture_base_url}/01-form-labels.html", browser=browser, settings=tool_settings
    ) as session:
        await session.page.set_content(EDGE_HTML)
        capture = await capture_images(session.page, settings=tool_settings, cap=10)
        missing = await screenshot_element(session.page, "#does-not-exist", settings=tool_settings)
    by_sel = {i.selector: i for i in capture.images}

    assert "#icon" not in by_sel  # unnamed, role-less inline svg: not an image to judge
    assert by_sel["#chart"].kind == "svg" and by_sel["#chart"].accessible_name == "Sales by month"
    assert by_sel["#css-img"].kind == "role_img" and by_sel["#css-img"].alt_flags == ["missing"]
    assert not by_sel["#hidden"].visible and not by_sel["#pixel"].visible
    assert by_sel["#logo"].in_link and by_sel["#logo"].alt_flags == ["empty_but_linked"]
    assert by_sel["#aria-hidden"].decorative

    captured = [c.info.selector for c in capture.captured]
    assert "#hidden" not in captured and "#pixel" not in captured
    assert captured[:2] == ["#css-img", "#logo"]  # flagged first, document order
    assert missing is None
