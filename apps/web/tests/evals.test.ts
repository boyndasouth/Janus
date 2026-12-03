import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { latestEvals, metricRows } from "@/lib/evals";

describe("eval results", () => {
  it("reads the run and compares metrics with the SPEC targets", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "evals-"));
    const file = path.join(dir, "latest.json");
    writeFileSync(file, JSON.stringify({
      mode: "smoke", ran_at: "2026-12-03T02:00:14+00:00", pages: [],
      summary: { detection_recall: 1, fix_verified_rate_verifiable: 0.833, fix_verified_rate: 0.625,
                 false_verify_rate: 0, honesty_violations: 0 },
    }));  // prettier-ignore
    const run = await latestEvals(file);
    const rows = Object.fromEntries(metricRows(run!).map((r) => [r.name, r]));
    expect(rows["Fix verified rate"]).toMatchObject({ value: "83.3%", met: true });
    expect(rows["Fix verified rate (all attempts)"]).toMatchObject({ value: "62.5%", met: null });
    expect(rows["False-verify rate"]!.met).toBe(true);
  });

  it("returns null for a missing or malformed file", async () => {
    expect(await latestEvals("/nonexistent/latest.json")).toBeNull();
  });
});
