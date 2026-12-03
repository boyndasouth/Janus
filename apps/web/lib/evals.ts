/** The latest eval run (evals/results/latest.json, written by evals/run_evals.py). Not an API
 * type: read from disk at build/render time and checked here. */
import { readFile } from "node:fs/promises";
import path from "node:path";

export type EvalPage = {
  page: string;
  attempted: number;
  verified: number;
  false_verified: number;
  requests: number;
  tokens: number;
  seconds: number;
  seeds: { seed: string; ok: boolean }[];
};

export type EvalRun = {
  mode: string;
  ran_at: string;
  summary: Record<string, number | boolean>;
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

export function evalsPath(): string {
  return process.env.EVALS_RESULTS_PATH || path.join(process.cwd(), "../../evals/results/latest.json");
}

export async function latestEvals(file = evalsPath()): Promise<EvalRun | null> {
  try {
    const data: unknown = JSON.parse(await readFile(file, "utf8"));
    return isRun(data) ? data : null;
  } catch {
    return null;
  }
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
  add("Fix verified rate", "fix_verified_rate_verifiable", pct, "≥ 70%", (x) => x >= 0.7, "verifiable attempts");
  add("Fix verified rate (all attempts)", "fix_verified_rate", pct, "tracked", null, "includes alt text and judgments, which always need a person");
  add("False-verify rate", "false_verify_rate", pct, "≤ 5%", (x) => x <= 0.05, "verified alone, rejected by the combined re-audit");
  add("Honesty violations", "honesty_violations", String, "0", (x) => x === 0, "banned claims in reports");
  add("Expectation match", "expectation_match", pct, "tracked", null, "fix outcomes as expected per fixture");
  add("LLM requests", "requests", String, "tracked", null);
  add("Tokens", "tokens", (x) => x.toLocaleString("en"), "tracked", null);
  return rows;
}
