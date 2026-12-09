import { readFileSync, existsSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import bundled from "@/lib/evals-latest.json";
import { isReplayed, latestEvals, metricRows, pageLabel } from "@/lib/evals";

const SOURCE = path.join(process.cwd(), "../../evals/results/latest.json");

describe("eval results", () => {
  it("compares metrics with the SPEC targets", () => {
    const run = latestEvals({
      mode: "full", ran_at: "2026-12-03T02:00:14+00:00", pages: [], cassette_mode: "off",
      summary: { detection_recall: 1, detection_precision: 0.75, fix_verified_rate_verifiable: 0.833,
                 fix_verified_rate: 0.625, false_verify_rate: 0, honesty_violations: 0,
                 median_page_seconds: 31.5 },
    });  // prettier-ignore
    const rows = Object.fromEntries(metricRows(run!).map((r) => [r.name, r]));
    expect(rows["Fix verified rate"]).toMatchObject({ value: "83.3%", met: true });
    expect(rows["Fix verified rate (all attempts)"]).toMatchObject({ value: "62.5%", met: null });
    expect(rows["Detection precision"]).toMatchObject({ value: "75%", met: false });
    expect(rows["False-verify rate"]!.met).toBe(true);
    expect(rows["Expectation match (issue level)"]).toBeUndefined(); // older runs lack the key: no row
    expect(rows["Median time per page"]!.value).toBe("31.5 s");
  });

  it("shows the 5-page scan estimate, without its time for replayed runs", () => {
    const summary = { est_tokens_per_5_page_scan: 61250, est_seconds_per_5_page_scan: 30.5 };
    const live = metricRows(latestEvals({ mode: "full", ran_at: "x", pages: [], cassette_mode: "off", summary })!);
    expect(Object.fromEntries(live.map((r) => [r.name, r.value]))).toMatchObject({
      "Tokens per 5-page scan (estimate)": "61,250",
      "Time per 5-page scan (estimate)": "30.5 s",
    });
    const replayed = metricRows(latestEvals({ mode: "full", ran_at: "x", pages: [], cassette_mode: "replay", summary })!);
    expect(replayed.map((r) => r.name)).not.toContain("Time per 5-page scan (estimate)");
  });

  it("prefers the measured 5-page scan over the estimate", () => {
    const summary = { est_tokens_per_5_page_scan: 61250, scan_5_pages_tokens: 48000, scan_5_pages_requests: 21, scan_5_pages_seconds: 140.2 };
    const rows = Object.fromEntries(metricRows(latestEvals({ mode: "full", ran_at: "x", pages: [], cassette_mode: "off", summary })!).map((r) => [r.name, r.value]));
    expect(rows).toMatchObject({ "Tokens per 5-page scan": "48,000", "LLM requests per 5-page scan": "21", "Time per 5-page scan": "140.2 s" });
    expect(rows["Tokens per 5-page scan (estimate)"]).toBeUndefined();
  });

  it("shows the per-finding metrics next to the issue-level match", () => {
    const run = latestEvals({ mode: "full", ran_at: "x", pages: [], cassette_mode: "replay",
                              summary: { expectation_match: 0.964, expectation_match_issue_level: 0.857,
                                         finding_verified_rate: 0.634, partly_fixed_issues: 3 } });  // prettier-ignore
    const rows = Object.fromEntries(metricRows(run!).map((r) => [r.name, r.value]));
    expect(rows).toMatchObject({ "Expectation match": "96.4%", "Expectation match (issue level)": "85.7%",
                                 "Findings verified": "63.4%", "Partly fixed issues": "3" });  // prettier-ignore
  });

  it("hides timings of replayed runs (they measure the tools only)", () => {
    const run = latestEvals({ mode: "full", ran_at: "x", pages: [], cassette_mode: "replay",
                              summary: { median_page_seconds: 4.1 } });  // prettier-ignore
    expect(isReplayed(run!)).toBe(true);
    expect(metricRows(run!).map((r) => r.name)).not.toContain("Median time per page");
  });

  it("rejects a malformed run and names the mini-site", () => {
    expect(latestEvals({ mode: 1 })).toBeNull();
    expect(pageLabel("site/index.html")).toBe("mini-site (2 pages)");
    expect(pageLabel("01-form-labels.html")).toBe("01-form-labels.html");
  });

  it("bundles the committed eval run (run `npm run gen:evals` after an eval run)", () => {
    expect(latestEvals(bundled)).not.toBeNull();
    if (!existsSync(SOURCE)) return; // only the web app was checked out
    expect(bundled).toEqual(JSON.parse(readFileSync(SOURCE, "utf8")));
  });
});
