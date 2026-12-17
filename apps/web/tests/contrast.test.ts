import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

/** WCAG 2.x contrast of every palette pair the design uses (docs/DESIGN_INSPECTION.md §2),
 * read from app/globals.css so a token change cannot slip under the minimums. */

const css = readFileSync(path.resolve(import.meta.dirname, "../app/globals.css"), "utf8");

type Palette = Record<string, string>;

/** Hex custom properties of each `:root {` / `[data-theme="dark"] {` block, in file order. */
function blocks(selector: ":root" | "dark"): Palette[] {
  const head = selector === ":root" ? /:root\s*\{/g : /\[data-theme="dark"\]\s*\{/g;
  const out: Palette[] = [];
  for (const match of css.matchAll(head)) {
    const body = css.slice(match.index + match[0].length, css.indexOf("}", match.index));
    const vars = Object.fromEntries(
      [...body.matchAll(/--([\w-]+):\s*(#[0-9a-f]{6})\s*;/gi)].map((m) => [m[1]!, m[2]!.toLowerCase()]),
    );
    if (Object.keys(vars).length) out.push(vars);
  }
  return out;
}

const [lightBase, lightMore] = blocks(":root");
const [darkBase, darkMore] = blocks("dark");

const PALETTES: Record<string, Palette> = {
  light: lightBase!,
  dark: darkBase!,
  "light, more contrast": { ...lightBase!, ...lightMore! },
  "dark, more contrast": { ...darkBase!, ...darkMore! },
};

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

const PAPERS = ["paper", "field", "carbon", "cabinet"];
const TEXT = 4.5;
const UI = 3;

/** [foreground, background, minimum] */
const PAIRS: [string, string, number][] = [
  ...["ink", "ink-soft", "stamp-red", "ledger"].flatMap((fg) => PAPERS.map((bg) => [fg, bg, TEXT] as [string, string, number])),
  ["stamp-red", "del-bg", TEXT],
  ["ledger", "ins-bg", TEXT],
  ["ink", "del-bg", TEXT],
  ["ink", "ins-bg", TEXT],
  ["on-ledger", "ledger", TEXT], // primary button
  ["paper", "ink", TEXT], // skip link, selection
  ...PAPERS.map((bg) => ["rule-strong", bg, UI] as [string, string, number]), // field borders
  ...PAPERS.map((bg) => ["ink", bg, UI] as [string, string, number]), // focus outline
];

describe("palette contrast", () => {
  it("finds all four palettes in globals.css", () => {
    for (const p of Object.values(PALETTES)) expect(Object.keys(p).length).toBeGreaterThanOrEqual(13);
  });

  for (const [name, palette] of Object.entries(PALETTES)) {
    it.each(PAIRS)(`${name}: %s on %s >= %s:1`, (fg, bg, min) => {
      expect(palette[fg], `--${fg} missing`).toBeDefined();
      expect(palette[bg], `--${bg} missing`).toBeDefined();
      expect(contrast(palette[fg]!, palette[bg]!)).toBeGreaterThanOrEqual(min);
    });
  }

  it("matches the ratios recorded in the design doc", () => {
    expect(contrast("#a0161b", "#f3efe3")).toBeCloseTo(6.96, 2);
    expect(contrast("#93b9ff", "#191e24")).toBeCloseTo(8.48, 2);
  });
});
