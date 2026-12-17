import type { Tone } from "@/components/ui/StatusBadge";
import { STAMPS } from "@/lib/copy/inspection";
import type { Cluster, Verification } from "@/lib/types";

/** A status as a stamp (docs/DESIGN_INSPECTION.md §4). `also` is a second stamp shown beside
 * the first (a partly corrected issue is also referred to a person). */
export type Label = { tone: Tone; word: string; also?: { tone: Tone; word: string } };

export const CLUSTER_STATUS: Partial<Record<string, Label>> & Record<Cluster["status"], Label> = {
  fixed_verified: { tone: "verified", word: STAMPS.passed },
  partly_fixed: { tone: "verified", word: STAMPS.partly, also: { tone: "human", word: STAMPS.referred } },
  needs_human: { tone: "human", word: STAMPS.referred },
  not_attempted: { tone: "neutral", word: STAMPS.noAttempt },
  open: { tone: "rejected", word: STAMPS.violation },
};

/** The stamp for an issue status. A status this page doesn't know yet (the API can be newer
 * than the web build) gets a black stamp with the status spelled out, never a crash. */
export function clusterStatus(status: string): Label {
  return CLUSTER_STATUS[status] ?? { tone: "neutral", word: status.replace(/_/g, " ") };
}

/** The outcome of one finding (one checked element or page-level result) inside an issue. */
export const FINDING_STATUS: Record<Cluster["findings"][number]["status"], { tone: Tone; word: string }> = {
  verified: { tone: "verified", word: STAMPS.passed },
  needs_human: { tone: "human", word: STAMPS.referred },
  not_attempted: { tone: "neutral", word: STAMPS.noAttempt },
  rejected: { tone: "rejected", word: STAMPS.failed },
};

/** The findings of a partly fixed issue that still need a person, as "kind: why". */
export function openFindings(findings: Cluster["findings"]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const f of findings) {
    if (f.status === "verified") continue;
    const line = f.reason ? `${f.kind}: ${f.reason}` : f.kind;
    if (!seen.has(line)) {
      seen.add(line);
      out.push(line);
    }
  }
  return out;
}

export const VERDICT: Record<Verification["status"], { tone: Tone; word: string }> = {
  verified: { tone: "verified", word: STAMPS.passed },
  rejected: { tone: "rejected", word: STAMPS.failed },
  needs_human: { tone: "human", word: STAMPS.referred },
};

/** A drafted fix that the Verifier has not re-tested yet. */
export const NOT_VERIFIED = { tone: "accent" as const, word: STAMPS.drafted };

export const IMPACT_ORDER = ["critical", "serious", "moderate", "minor"];

export function wcagLabel(sc: string[]): string {
  return sc.length ? `WCAG ${sc.join(", ")}` : "Best practice";
}

export function pagePath(url: string): string {
  try {
    const u = new URL(url);
    return u.pathname === "/" ? u.host : u.pathname;
  } catch {
    return url;
  }
}

const CHECK_LABELS: Record<string, string> = {
  axe: "axe rule",
  keyboard: "keyboard walk",
  aria: "accessibility tree",
  placeholder: "visible label",
};

export function checkLabel(check: string): string {
  const [kind, rest] = check.split(":", 2);
  const base = CHECK_LABELS[kind ?? ""] ?? kind ?? check;
  return rest ? `${base}: ${rest}` : base;
}
