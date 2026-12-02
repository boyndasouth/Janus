"""Image discovery and element screenshots for the Vision Inspector.

Deterministic only: this module finds images, flags suspicious alt text with simple rules, and
captures a bounded number of element screenshots. Whether an alt text is *accurate* is the
Vision Inspector's judgment, never decided here.

Known limits (reported, not hidden): CSS background images and <canvas> are not listed;
inline <svg> is listed only when it has role="img" or an accessible name.
"""

from __future__ import annotations

import io
import re
from typing import Any, cast

from PIL import Image
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page

from curbcut.core.config import Settings
from curbcut.models.keyboard import BBox
from curbcut.models.vision import AltFlag, CapturedImage, ImageCapture, ImageInfo, ImageKind
from curbcut.tools.dom_js import SELECTOR_JS

_MIN_SIDE_PX = 8  # smaller images are tracking pixels/spacers, never worth a vision call
_SCREENSHOT_TIMEOUT_MS = 5_000
_FILENAME_RE = re.compile(
    r"(\.(jpe?g|png|gif|webp|svg|bmp|tiff?|avif|heic)$)|(^(img|dsc|dcim|pxl|screenshot)[\s_-]?\d+)",
    re.IGNORECASE,
)

_LIST_JS = (
    "() => {"
    + SELECTOR_JS
    + r"""
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const nameOf = (el) => {
    const ids = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    const byIds = clean(ids.map((id) => document.getElementById(id)?.textContent || '').join(' '));
    const svgTitle = el.tagName === 'svg' ? el.querySelector(':scope > title')?.textContent : '';
    return byIds || clean(el.getAttribute('aria-label')) || clean(el.getAttribute('alt')) ||
           clean(svgTitle) || clean(el.getAttribute('title'));
  };
  const kindOf = (el) => {
    if (el.tagName === 'IMG') return 'img';
    if (el.tagName === 'INPUT') return 'input_image';
    if (el.tagName === 'svg') return 'svg';
    return 'role_img';
  };
  const out = [];
  const nodes = document.querySelectorAll(
    'img, input[type=image], svg, [role=img]:not(img):not(svg)');
  for (const el of nodes) {
    const kind = kindOf(el);
    if (kind === 'svg' && el.getAttribute('role') !== 'img' && !nameOf(el)) continue;
    if (kind === 'svg' && el.parentElement?.closest('svg')) continue;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    const role = el.getAttribute('role');
    const control = el.closest('a[href], button');
    const controlText = control ? clean(control.innerText) : '';
    out.push({
      selector: sel(el),
      kind,
      src: el.currentSrc || el.getAttribute('src') ||
           el.querySelector?.('image')?.getAttribute('href') || null,
      alt: el.hasAttribute('alt') ? el.getAttribute('alt') : null,
      name: nameOf(el),
      decorative: (el.hasAttribute('alt') && el.getAttribute('alt').trim() === '' &&
                   !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby')) ||
                  role === 'presentation' || role === 'none' ||
                  !!el.closest('[aria-hidden="true"]'),
      in_link: !!control,
      control_has_text: controlText.length > 0,
      visible: r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' &&
               cs.display !== 'none' && parseFloat(cs.opacity) > 0,
      bbox: { x: r.x, y: r.y, width: r.width, height: r.height },
    });
  }
  return out;
}"""
)


def alt_flags(
    *,
    kind: ImageKind,
    alt: str | None,
    name: str,
    decorative: bool,
    in_link: bool,
    control_has_text: bool,
    settings: Settings,
) -> list[AltFlag]:
    """Rule-based hints about an image's text alternative (used only for prioritising)."""
    flags: list[AltFlag] = []
    if decorative:
        if in_link and not control_has_text:
            flags.append("empty_but_linked")
        return flags
    text = " ".join(name.split())
    if not text and (alt is None or kind in ("svg", "role_img")):
        return ["missing"]
    if _FILENAME_RE.search(text):
        flags.append("filename")
    if text.lower().strip(" .") in settings.generic_alt_texts:
        flags.append("generic")
    if len(text) > settings.alt_max_chars:
        flags.append("too_long")
    return flags


async def list_images(page: Page, *, settings: Settings) -> list[ImageInfo]:
    raw = cast(list[dict[str, Any]], await page.evaluate(_LIST_JS))
    images: list[ImageInfo] = []
    for item in raw:
        box = item["bbox"]
        visible = bool(item["visible"]) and min(box["width"], box["height"]) >= _MIN_SIDE_PX
        images.append(
            ImageInfo(
                selector=item["selector"],
                kind=item["kind"],
                src=item["src"],
                alt=item["alt"],
                accessible_name=item["name"],
                decorative=item["decorative"],
                in_link=item["in_link"],
                visible=visible,
                bbox=BBox(**box) if visible else None,
                alt_flags=alt_flags(
                    kind=item["kind"],
                    alt=item["alt"],
                    name=item["name"],
                    decorative=item["decorative"],
                    in_link=item["in_link"],
                    control_has_text=item["control_has_text"],
                    settings=settings,
                ),
            )
        )
    return images


def fit_png(png: bytes, max_px: int, min_px: int) -> tuple[bytes, int, int]:
    """Bound an image for vision models: longest side <= max_px, both sides >= min_px.

    Small images are upscaled (keeps icons legible; some providers reject tiny images), and
    extreme aspect ratios are padded with white instead of breaking the max bound.
    """
    with Image.open(io.BytesIO(png)) as img:
        width, height = img.size
        scale = 1.0
        if max(width, height) > max_px:
            scale = max_px / max(width, height)
        elif min(width, height) < min_px:
            scale = min(min_px / min(width, height), max_px / max(width, height))
        if scale == 1.0 and min(width, height) >= min_px:
            return png, width, height
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        out = img.convert("RGB").resize(size, Image.Resampling.LANCZOS)
        if min(size) < min_px:
            canvas = Image.new("RGB", (max(size[0], min_px), max(size[1], min_px)), "white")
            canvas.paste(out, ((canvas.width - size[0]) // 2, (canvas.height - size[1]) // 2))
            out = canvas
        buf = io.BytesIO()
        out.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), out.width, out.height


async def screenshot_element(
    page: Page, selector: str, *, settings: Settings
) -> tuple[bytes, int, int] | None:
    """PNG of one element (downscaled), or None if it is missing, hidden or times out."""
    locator = page.locator(selector).first
    try:
        if await locator.count() == 0:
            return None
        png = await locator.screenshot(
            animations="disabled", caret="hide", timeout=_SCREENSHOT_TIMEOUT_MS
        )
    except PlaywrightError:
        return None
    return fit_png(png, settings.vision_max_image_px, settings.vision_min_image_px)


def _priority(info: ImageInfo) -> int:
    if info.alt_flags:
        return 0  # missing / filename / generic / too long / empty alt on an image-only link
    if not info.decorative:
        return 1  # has a plausible alt: check it is accurate
    return 2  # marked decorative: check it really carries no information


async def capture_images(page: Page, *, settings: Settings, cap: int | None = None) -> ImageCapture:
    """List images and screenshot the highest-priority visible ones, up to `cap`."""
    limit = settings.max_vision_images_per_page if cap is None else cap
    images = await list_images(page, settings=settings)
    ranked = sorted(
        (i for i in images if i.visible), key=_priority
    )  # stable: document order within a tier
    captured: list[CapturedImage] = []
    not_captured: list[str] = []
    for info in ranked:
        shot = (
            None
            if len(captured) >= limit
            else await screenshot_element(page, info.selector, settings=settings)
        )
        if shot is None:
            not_captured.append(info.selector)
            continue
        png, width, height = shot
        captured.append(CapturedImage(info=info, png=png, width=width, height=height))
    return ImageCapture(url=page.url, images=images, captured=captured, not_captured=not_captured)
