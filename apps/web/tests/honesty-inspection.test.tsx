/**
 * The Inspection Tags wording rule (docs/DESIGN_INSPECTION.md §5, owner's addition 2): the office
 * never approves, certifies or passes a site. These patterns apply to user-facing strings only,
 * from three sources: (a) the copy deck, (b) the rendered DOM of each inspection screen, and
 * (c) JSX text and string literals in .tsx files, read with the TypeScript compiler API (so
 * identifiers and comments are skipped). The older whole-file test (honesty.test.ts) stays.
 *
 * A legitimate match is listed in EXCEPTIONS with its reason, never by loosening a pattern.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

import { cleanup, render } from "@testing-library/react";
import type { ReactElement } from "react";
import ts from "typescript";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ScanHistory } from "@/components/dashboard/ScanHistory";
import { CertificateWithheld } from "@/components/results/CertificateWithheld";
import { FixList } from "@/components/results/FixList";
import { IssueList } from "@/components/results/IssueList";
import { NeedsHuman } from "@/components/results/NeedsHuman";
import { ReportView } from "@/components/results/ReportView";
import { ResultTabs } from "@/components/results/ResultTabs";
import { ScoreCard } from "@/components/scan/ScoreCard";
import { COPY_DECK } from "@/lib/copy/inspection";

import { meta as fileMeta, report, reportStates, scanSummary, someCluster } from "./report-fixtures";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/" }));
vi.mock("@/lib/use-session", () => ({ useSession: () => null }));
vi.mock("@/lib/browser-api", () => ({ browserCall: vi.fn() }));
vi.mock("@/lib/use-reduced-motion", () => ({ useReducedMotion: () => true }));
const { ScanForm } = await import("@/components/landing/ScanForm");

afterEach(cleanup);

const PATTERNS: RegExp[] = [
  /\bapproved\b/i,
  /\bcertif/i,
  /passed inspection/i,
  /certified accessible/i,
  /certificate\b[^.]*\b(?:issued|granted)\b/i,
];

/** Phrases that legitimately match a pattern. A match is excused only when it lies entirely
 * inside one of these phrases, so "Certificate of Occupancy issued" is still caught. */
const EXCEPTIONS: { phrase: string; why: string }[] = [
  { phrase: "Certificate of Occupancy", why: "the certificate's name; it is always stamped withheld" },
  {
    phrase: "this certificate is never issued by a machine",
    why: "the standing rule says the certificate is never issued",
  },
  {
    phrase: "does not certify that any site meets",
    why: "the landing fine print denies certification (design doc D1)",
  },
];

/** [start, end) of every occurrence of every exception phrase in the text. */
function excused(text: string): [number, number][] {
  const lower = text.toLowerCase();
  return EXCEPTIONS.flatMap(({ phrase }) => {
    const spans: [number, number][] = [];
    for (let at = lower.indexOf(phrase.toLowerCase()); at >= 0; at = lower.indexOf(phrase.toLowerCase(), at + 1)) {
      spans.push([at, at + phrase.length]);
    }
    return spans;
  });
}

function offending(text: string): RegExp[] {
  const spans = excused(text);
  return PATTERNS.filter((re) =>
    [...text.matchAll(new RegExp(re.source, "gi"))].some((m) => {
      const start = m.index;
      const end = start + m[0].length;
      return !spans.some(([a, b]) => a <= start && end <= b);
    }),
  );
}

function hits(strings: { where: string; text: string }[]): string[] {
  return strings.flatMap(({ where, text }) => {
    const bad = offending(text);
    return bad.length ? [`${where}: ${JSON.stringify(text)} matches ${bad.join(", ")}`] : [];
  });
}

describe("the patterns themselves", () => {
  it.each([
    "Site approved",
    "Certified true copy",
    "The premises passed inspection",
    "certified accessible",
    "Certificate of Occupancy issued",
    "A certificate was granted",
  ])("catch %j", (text) => expect(offending(text)).not.toEqual([]));

  it("let each listed exception through, but only that phrase", () => {
    for (const { phrase } of EXCEPTIONS) expect(offending(phrase)).toEqual([]);
    expect(offending("Certificate of Occupancy: issued")).not.toEqual([]);
  });
});

// ---- (a) the copy deck ----------------------------------------------------------------------

/** Every string in the deck; functions are called with sample arguments. */
function deckStrings(value: unknown, where: string): { where: string; text: string }[] {
  if (typeof value === "string") return [{ where, text: value }];
  if (typeof value === "function") {
    const samples = [[0], [1], [2], [-3], ["html", "1", "2"], [5, 15, true], [5, 15, false]];
    return samples.flatMap((args) => {
      const out = (value as (...a: unknown[]) => unknown)(...args);
      return typeof out === "string" ? [{ where: `${where}(${args.join(", ")})`, text: out }] : [];
    });
  }
  if (value && typeof value === "object") {
    return Object.entries(value).flatMap(([k, v]) => deckStrings(v, `${where}.${k}`));
  }
  return [];
}

describe("(a) copy deck", () => {
  it("never approves, certifies or passes a site", () => {
    const strings = deckStrings(COPY_DECK, "COPY_DECK");
    expect(strings.length).toBeGreaterThan(100);
    expect(hits(strings)).toEqual([]);
  });
});

// ---- (b) rendered DOM -----------------------------------------------------------------------

function domText(ui: ReactElement): string {
  const { container } = render(ui);
  const attrs = [...container.querySelectorAll("[aria-label], [alt], [title]")].flatMap((el) =>
    ["aria-label", "alt", "title"].map((a) => el.getAttribute(a) ?? ""),
  );
  const text = [container.textContent ?? "", ...attrs].join("\n");
  cleanup();
  return text;
}

const verified = {
  ...someCluster({ id: "c9", status: "fixed_verified", status_reason: null }),
  proposals: [
    {
      id: "p1",
      attempt: 1,
      patch_type: "html",
      before_html: null,
      after_html: null,
      css: null,
      rationale: "Add a label.",
      wcag_sc: ["1.3.1"],
      edits: [
        { page_index: 0, selector: "#email", kind: "html", before_html: "<input>", after_html: "<label>E <input></label>", set: {}, remove: [] },
      ],
      verification: {
        status: "verified",
        reason: "targeted findings are gone",
        violations_before: 1,
        violations_after: 0,
        new_violations: [],
        checks: [{ page_index: 0, check: "axe:label", before: 1, after: 0, determinate: true, detail: "" }],
        warnings: [],
        evidence_urls: [],
      },
    },
  ],
} as ReturnType<typeof someCluster>;

const SCREENS: [string, ReactElement][] = [
  ["application form", <ScanForm key="f" />],
  ["violation tags", <IssueList key="i" clusters={[someCluster(), verified]} />],
  ["correction notices", <FixList key="n" clusters={[verified]} />],
  ["scorecard", <ScoreCard key="s" before={31} after={96} counts={{ verified: 3, rejected: 0, needs_human: 1 }} finished />],
  ["certificate", <CertificateWithheld key="c" referred={0} />],
  ["referrals", <NeedsHuman key="r" clusters={[someCluster()]} report={report()} />],
  [
    "case file cabinet",
    <ScanHistory
      key="d"
      first={{
        items: [
          scanSummary("3f9a12c4-0000-4000-8000-000000000001"),
          scanSummary("3f9a12c4-0000-4000-8000-000000000002", { status: "failed", rescan_of: "x" }),
        ],
        next_before: "c",
      }}
    />,
  ],
  ["empty cabinet", <ScanHistory key="e" first={{ items: [], next_before: null }} />],
  ["tabs while the file is pending", <ResultTabs key="t" clusters={[]} report={null} reportState="pending" inProgress meta={fileMeta} />],
  ...reportStates().map(
    (s) => [`inspector's file (${s.name})`, <ReportView key={s.name} report={s.report} meta={fileMeta} />] as [string, ReactElement],
  ),
];

describe("(b) rendered screens", () => {
  it.each(SCREENS)("%s never approves, certifies or passes a site", (where, ui) => {
    expect(hits([{ where, text: domText(ui) }])).toEqual([]);
  });
});

// ---- (c) JSX text and string literals in .tsx files ------------------------------------------

const root = path.resolve(import.meta.dirname, "..");
/** Attributes whose values are never shown to a person. */
const NOT_SHOWN = new Set([
  "className", "href", "id", "key", "htmlFor", "type", "name", "role", "src", "rel", "target", "viewBox", "d",
  "aria-labelledby", "aria-describedby", "aria-controls", "aria-hidden", "autoComplete", "inputMode",
]);

function tsxFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return tsxFiles(full);
    return name.endsWith(".tsx") ? [full] : [];
  });
}

function shown(node: ts.Node): boolean {
  for (let p = node.parent; p; p = p.parent) {
    if (ts.isImportDeclaration(p) || ts.isExportDeclaration(p) || ts.isTypeNode(p)) return false;
    if (ts.isJsxAttribute(p)) return !NOT_SHOWN.has(p.name.getText()) && !p.name.getText().startsWith("data-");
    if (ts.isCallExpression(p) && /^(cx|clsx|buttonClass)$/.test(p.expression.getText())) return false;
  }
  return true;
}

function literals(file: string): { where: string; text: string }[] {
  const source = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const out: { where: string; text: string }[] = [];
  const visit = (node: ts.Node) => {
    let text: string | null = null;
    if (ts.isJsxText(node)) text = node.getText().replace(/\s+/g, " ").trim();
    else if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) text = node.text;
    else if (ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) text = node.text;
    if (text && shown(node)) {
      const line = source.getLineAndCharacterOfPosition(node.getStart()).line + 1;
      out.push({ where: `${path.relative(root, file)}:${line}`, text });
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return out;
}

describe("(c) JSX text and string literals", () => {
  it.each(["app", "components"])("%s/*.tsx never approves, certifies or passes a site", (dir) => {
    const strings = tsxFiles(path.join(root, dir)).flatMap(literals);
    expect(strings.length).toBeGreaterThan(50);
    expect(hits(strings)).toEqual([]);
  });
});
