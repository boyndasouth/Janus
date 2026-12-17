import { readFileSync } from "node:fs";
import path from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ViolationTag } from "@/components/results/ViolationTag";
import { Stamp, stampTilt } from "@/components/ui/Stamp";
import { caseNumber } from "@/lib/copy/inspection";
import type { Cluster } from "@/lib/types";

const css = readFileSync(path.resolve(import.meta.dirname, "../app/globals.css"), "utf8");

describe("Stamp", () => {
  it("is real sentence-case text; uppercase and tilt are CSS only", () => {
    render(<Stamp tone="verified">Re-inspected: passed</Stamp>);
    const stamp = screen.getByText("Re-inspected: passed");
    expect(stamp.textContent).toBe("Re-inspected: passed");
    expect(stamp.className).toContain("stamp-ledger");
    expect(stamp.style.getPropertyValue("--stamp-rot")).toMatch(/^-?\d+(\.5)?deg$/);
  });

  it("tilts at most 3 degrees, the same way every render", () => {
    for (const word of ["Violation", "Referred to human inspector", "Withheld — pending human inspection", "x"]) {
      const tilt = stampTilt(word);
      expect(Math.abs(tilt)).toBeLessThanOrEqual(3);
      expect(stampTilt(word)).toBe(tilt);
    }
  });

  it("drops the tilt, the tape rotation and the thunk under reduced motion and more contrast", () => {
    // every top-level block of the media query, joined (a block ends at a "}" in column 0)
    const blocks = (query: string) =>
      css
        .split(`@media ${query} {\n`)
        .slice(1)
        .map((rest) => rest.slice(0, rest.indexOf("\n}\n")))
        .join("\n");
    const reduced = blocks("(prefers-reduced-motion: reduce)");
    expect(reduced).toMatch(/\.stamp \{\s*transform: none;/);
    expect(reduced).toMatch(/\.stamp-new \{\s*animation: none;/);
    expect(reduced).toMatch(/\.exhibit::before \{\s*transform: none;/);
    const more = blocks("(prefers-contrast: more)");
    expect(more).toMatch(/\.stamp \{\s*transform: none;/);
    expect(more).toMatch(/\.exhibit::before \{\s*display: none;/);
  });
});

describe("ViolationTag", () => {
  const cluster = {
    id: "c1",
    title: "Form fields without labels",
    status: "needs_human",
    status_reason: "a person must confirm the label wording",
    root_cause: null,
    impact: "serious",
    wcag_sc: ["1.3.1"],
    pages: ["http://example.test/"],
    page_count: 1,
    selectors: ["#email"],
    source_agents: "auditor",
    findings: [],
    proposals: [],
    priority: 1,
  } as unknown as Cluster;

  it("is a list item with an article, a heading, the stamp in words and a hidden eyelet", () => {
    render(
      <ul>
        <ViolationTag cluster={cluster} number={3} />
      </ul>,
    );
    expect(screen.getByRole("article", { name: "Form fields without labels" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3, name: "Form fields without labels" })).toBeTruthy();
    expect(screen.getByText("Tag No. 03")).toBeTruthy();
    expect(screen.getByText("Referred to human inspector")).toBeTruthy();
    expect(screen.getByText("WCAG 1.3.1")).toBeTruthy();
    const svg = document.querySelector("svg")!;
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(svg.getAttribute("focusable")).toBe("false");
  });
});

describe("caseNumber", () => {
  it("uses the year received and the scan id's first 8 hex digits", () => {
    expect(caseNumber("3f9a12c4-0000-4000-8000-000000000000", "2026-12-16T14:02:00Z")).toBe("JNS-26-3F9A12C4");
    expect(caseNumber("3f9a12c4-0000-4000-8000-000000000000")).toBe("JNS-3F9A12C4");
  });
});
