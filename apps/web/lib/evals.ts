/** The published eval run: a copy of evals/results/latest.json (written by
 * evals/run_evals.py) bundled at build time, so the page needs no file system or repo checkout
 * at runtime (Vercel). `npm run gen:evals` refreshes the copy; a test fails when it drifts. */
import bundled from "./evals-latest.json";

export type EvalPage = {
  page: string;
  attempted: number;
  verified: number;
  false_verified: number;
  requests: number;
  tokens: number;
  seconds: number;
  labeled?: boolean;
  seeds: { seed: string; ok: boolean | null }[];
};

export type EvalRun = {
  mode: string;
  ran_at: string;
  models?: { primary?: string; fallbacks?: string[]; vision?: string };
  cassette_mode?: string;
  summary: Record<string, number | boolean | null>;
  pages: EvalPage[];
};

function isRun(value: unknown): value is EvalRun {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.mode === "string" &&
    typeof v.ran_at === "string" &&
    !!v.summary &&
    typeof v.summary === "object" &&
    Array.isArray(v.pages)
  );
}

export function latestEvals(data: unknown = bundled): EvalRun | null {
  return isRun(data) ? data : null;
}

/** Replayed runs reuse recorded model answers: their timings measure the tools only. */
export function isReplayed(run: EvalRun): boolean {
  return run.cassette_mode === "replay";
}

export function pageLabel(page: string): string {
  return page === "site/index.html" ? "mini-site (2 pages)" : page;
}

export type MetricRow = { name: string; value: string; target: string; met: boolean | null; note?: string };

const pct = (x: number) => `${Math.round(x * 1000) / 10}%`;

/** SPEC §11 metrics against their MVP targets (null = tracked, no target). */
export function metricRows(run: EvalRun): MetricRow[] {
  const s = run.summary;
  const num = (k: string) => (typeof s[k] === "number" ? (s[k] as number) : null);
  const rows: MetricRow[] = [];
  const add = (name: string, key: string, fmt: (x: number) => string, target: string, ok: ((x: number) => boolean) | null, note?: string) => {
    const x = num(key);
    if (x === null) return;
    rows.push({ name, value: fmt(x), target, met: ok ? ok(x) : null, note });
  };
  add("Detection recall", "detection_recall", pct, "≥ 85%", (x) => x >= 0.85, "seeded issues found");
  add("Detection precision", "detection_precision", pct, "≥ 80%", (x) => x >= 0.8, "findings that are real issues on the fixture pages");
  add("Fix verified rate", "fix_verified_rate_verifiable", pct, "≥ 70%", (x) => x >= 0.7, "verifiable attempts");
  add("Fix verified rate (all attempts)", "fix_verified_rate", pct, "tracked", null, "includes alt text and judgments, which always need a person");
  add("False-verify rate", "false_verify_rate", pct, "≤ 5%", (x) => x <= 0.05, "verified alone, rejected by the combined re-audit");
  add("Honesty violations", "honesty_violations", String, "0", (x) => x === 0, "banned claims in reports");
  add("Expectation match", "expectation_match", pct, "tracked", null, "fix outcomes as expected, each seed graded by its own finding");
  add("Expectation match (issue level)", "expectation_match_issue_level", pct, "tracked", null, "each seed graded by its whole issue's status");
  add("Findings verified", "finding_verified_rate", pct, "tracked", null, "targeted findings whose fix was verified, of attempted issues");
  add("Partly fixed issues", "partly_fixed_issues", String, "tracked", null, "fix verified for some findings; the rest need a person");
  if (!isReplayed(run)) {
    add("Median time per page", "median_page_seconds", (x) => `${x} s`, "tracked", null);
    if (num("scan_5_pages_tokens") === null) {
      add("Time per 5-page scan (estimate)", "est_seconds_per_5_page_scan", (x) => `${x} s`, "tracked", null, "5 × the median time per audited page");
    }
  }
  if (num("scan_5_pages_tokens") !== null) {
    add("Tokens per 5-page scan", "scan_5_pages_tokens", (x) => x.toLocaleString("en"), "tracked", null, `measured: one scan of the eval mini-site with a 5-page budget (${num("scan_5_pages_audited") ?? "?"} pages audited)`);
    add("LLM requests per 5-page scan", "scan_5_pages_requests", String, "tracked", null, "measured, same scan");
    if (!isReplayed(run)) {
      add("Time per 5-page scan", "scan_5_pages_seconds", (x) => `${x} s`, "tracked", null, "measured, same scan");
    }
  } else {
    add("Tokens per 5-page scan (estimate)", "est_tokens_per_5_page_scan", (x) => x.toLocaleString("en"), "tracked", null, "5 × the median tokens per audited page");
  }
  add("LLM requests", "requests", String, "tracked", null);
  add("Tokens", "tokens", (x) => x.toLocaleString("en"), "tracked", null);
  return rows;
}
