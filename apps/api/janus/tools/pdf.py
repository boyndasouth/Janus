"""Print an HTML document we built ourselves to a tagged PDF with Chromium.

The document is self-contained (inline CSS, screenshots as data: URIs), so the browser context
needs no network: JavaScript is off, the context is offline, service workers are blocked and
every request that still gets out (a stray <link>, a font URL) is aborted and counted. The PDF is
tagged (structure tree, /Lang, /Alt on images) and gets a bookmark outline from the headings.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Route, async_playwright


class PdfRenderError(Exception):
    """Chromium could not print the document (timeout or browser failure)."""


@dataclass
class PdfResult:
    pdf: bytes
    blocked_requests: list[str] = field(default_factory=list[str])
    """Requests the document tried to make (all refused). Empty for our own print page."""


async def html_to_pdf(html: str, *, footer_html: str, timeout_s: float) -> PdfResult:
    """A4, tagged, with an outline and a page footer. Raises PdfRenderError."""
    try:
        return await asyncio.wait_for(_render(html, footer_html), timeout=timeout_s)
    except TimeoutError as exc:
        raise PdfRenderError(f"render timed out after {timeout_s:g} s") from exc
    except PlaywrightError as exc:
        raise PdfRenderError(f"browser error: {type(exc).__name__}") from exc


async def _render(html: str, footer_html: str) -> PdfResult:
    blocked: list[str] = []

    async def refuse(route: Route) -> None:
        blocked.append(route.request.url[:200])
        await route.abort("blockedbyclient")

    async with async_playwright() as pw:
        # --disable-dev-shm-usage: the API container keeps Docker's small default /dev/shm.
        browser = await pw.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
        try:
            context = await browser.new_context(
                java_script_enabled=False,
                offline=True,
                service_workers="block",
                accept_downloads=False,
            )
            await context.route("**/*", refuse)
            page = await context.new_page()
            await page.set_content(html, wait_until="load")
            pdf = await page.pdf(
                format="A4",
                print_background=True,
                tagged=True,
                outline=True,
                display_header_footer=True,
                header_template="<span></span>",
                footer_template=footer_html,
                margin={"top": "16mm", "bottom": "18mm", "left": "16mm", "right": "16mm"},
            )
        finally:
            await browser.close()
    return PdfResult(pdf=pdf, blocked_requests=blocked)
