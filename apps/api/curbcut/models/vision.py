"""Models for image discovery and capture (input to the Vision Inspector)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from curbcut.models.keyboard import BBox

ImageKind = Literal["img", "input_image", "svg", "role_img"]

AltFlag = Literal["missing", "filename", "generic", "too_long", "empty_but_linked"]
"""Deterministic hints only, used to decide which images the Vision Inspector looks at first.
They are not findings: missing alt is reported by axe (image-alt), and whether an alt text is
accurate is the Vision Inspector's judgment."""


class ImageInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    selector: str
    kind: ImageKind
    src: str | None
    alt: str | None
    """The alt attribute as written; None when the attribute is absent."""
    accessible_name: str
    """aria-labelledby > aria-label > alt > title, whitespace-collapsed."""
    decorative: bool
    """alt="" , role=presentation/none, or aria-hidden=true."""
    in_link: bool
    """Inside an <a href> or <button>: the image may be the control's only name."""
    visible: bool
    bbox: BBox | None
    alt_flags: list[AltFlag]


class CapturedImage(BaseModel):
    model_config = ConfigDict(frozen=True)

    info: ImageInfo
    png: bytes = Field(repr=False, exclude=True)
    """Element screenshot, downscaled so the longest side is at most VISION_MAX_IMAGE_PX."""
    width: int
    height: int


class ImageCapture(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    images: list[ImageInfo]
    """Every image found, captured or not."""
    captured: list[CapturedImage]
    """At most MAX_VISION_IMAGES_PER_PAGE, highest-priority first."""
    not_captured: list[str]
    """Selectors of visible images left out because of the cap or a failed screenshot."""
