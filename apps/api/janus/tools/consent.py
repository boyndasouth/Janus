"""Cookie-consent banners from known consent platforms: find one and hide it for a while.

Policy (docs/DECISIONS.md): a banner is part of the page, so axe and the accessibility tree
audit it as it is. The keyboard walk and image screenshots run with a known banner hidden by
CSS, because a modal consent dialog would otherwise end the walk in a "focus trap" that is
really the dialog doing its job, and would cover the screenshots. Nothing is clicked and no
consent is given. Hiding is undone afterwards, so later checks on the same page see the
banner again. The report then asks for a manual keyboard check of the banner.

Only known platforms are matched, by their root elements. A home-made banner is audited like
any other content: a guess could hide real page content.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import cast

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page

# (platform, root and overlay selectors). Best effort: checked against the fixtures only.
CONSENT_BANNERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("OneTrust", ("#onetrust-consent-sdk",)),
    ("Cookiebot", ("#CybotCookiebotDialog", "#CybotCookiebotDialogBodyUnderlay")),
    ("Didomi", ("#didomi-host",)),
    ("Usercentrics", ("#usercentrics-root", "#usercentrics-cmp-ui")),
    ("TrustArc", ("#truste-consent-track", ".truste_overlay", ".truste_box_overlay")),
    ("Quantcast Choice", (".qc-cmp2-container",)),
    ("Osano", (".osano-cm-window",)),
    ("Complianz", ("#cmplz-cookiebanner-container",)),
    ("CookieYes", (".cky-consent-container", ".cky-overlay")),
    ("iubenda", ("#iubenda-cs-banner",)),
    ("Borlabs Cookie", ("#BorlabsCookieBox",)),
    ("Sourcepoint", ("[id^='sp_message_container']",)),
    ("Cookie Script", ("#cookiescript_injected",)),
    ("Axeptio", ("#axeptio_overlay",)),
)

_STYLE_ID = "janus-consent-hidden"

# Returns the first platform with a visible root, after hiding all of its selectors.
_HIDE_JS = """
({ banners, styleId }) => {
  const shown = (el) => {
    if (!el.getClientRects().length) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden';
  };
  for (const [name, selectors] of banners) {
    const found = selectors.some((s) => [...document.querySelectorAll(s)].some(shown));
    if (!found) continue;
    const style = document.createElement('style');
    style.id = styleId;
    style.textContent = selectors.join(',\\n') + ' { display: none !important; }';
    (document.head || document.documentElement).append(style);
    return name;
  }
  return null;
}
"""

_SHOW_JS = "(styleId) => { document.getElementById(styleId)?.remove(); }"


async def hide_consent_banner(page: Page) -> str | None:
    """Hide a visible banner from a known platform; return the platform's name, or None."""
    return cast(
        str | None,
        await page.evaluate(
            _HIDE_JS, {"banners": [list(b) for b in CONSENT_BANNERS], "styleId": _STYLE_ID}
        ),
    )


async def show_consent_banner(page: Page) -> None:
    try:
        await page.evaluate(_SHOW_JS, _STYLE_ID)
    except PlaywrightError:
        pass  # the page is closing; nothing to restore


@asynccontextmanager
async def consent_banner_hidden(page: Page) -> AsyncGenerator[str | None]:
    """Hide a known consent banner for the duration of the block, then show it again.
    Yields the platform's name, or None when no known banner is visible."""
    name = await hide_consent_banner(page)
    try:
        yield name
    finally:
        if name is not None:
            await show_consent_banner(page)
