/** ThemeScript: a server-rendered script before paint; on a fresh client render no <script>
 * element (React 19 logs an error for one) but the saved theme is still applied. */
import { render } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ThemeScript } from "@/components/layout/ThemeScript";

afterEach(() => {
  delete document.documentElement.dataset.theme;
  localStorage.clear();
  vi.unstubAllGlobals();
});

describe("ThemeScript", () => {
  it("puts the theme script in the server HTML", () => {
    expect(renderToString(<ThemeScript />)).toMatch(/^<script>\(function\(\)\{try\{var c=localStorage/);
  });

  it("renders no script on a fresh client render and applies the saved choice", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    localStorage.setItem("janus-theme", "dark");
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const { container } = render(<ThemeScript />);
    expect(container.querySelector("script")).toBeNull();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(errors).not.toHaveBeenCalled();
    errors.mockRestore();
  });

  it("leaves a theme the server script already set alone", () => {
    document.documentElement.dataset.theme = "light";
    localStorage.setItem("janus-theme", "dark");
    render(<ThemeScript />);
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});
