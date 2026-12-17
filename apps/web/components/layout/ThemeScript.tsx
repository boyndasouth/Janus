"use client";

import { useLayoutEffect, useSyncExternalStore } from "react";

import { applyTheme, THEME_KEY, THEME_SCRIPT } from "@/lib/theme";

const noop = () => () => {};

/** The pre-paint theme script. It is in the server HTML (and kept while hydrating), so it runs
 * before first paint. When React renders the root layout afresh on the client (the dev not-found
 * shell, an error recovery), it renders no <script>: React 19 never runs a script created on the
 * client and logs a dev console error for one, which the Next dev indicator counted as an
 * "Issue". The layout effect applies the saved choice in that case instead. */
export function ThemeScript() {
  const fromServer = useSyncExternalStore(noop, () => false, () => true);
  useLayoutEffect(() => {
    if (fromServer || document.documentElement.dataset.theme) return;
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(THEME_KEY);
    } catch {}
    applyTheme(saved === "dark" || saved === "light" ? saved : "system");
  }, [fromServer]);
  return fromServer ? <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} /> : null;
}
