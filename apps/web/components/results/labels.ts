import type { Tone } from "@/components/ui/StatusBadge";
import type { Cluster, Verification } from "@/lib/types";

type Label = { tone: Tone; word: string };

export const CLUSTER_STATUS: Partial<Record<string, Label>> & Record<Cluster["status"], Label> = {
  fixed_verified: { tone: "verified", word: "Fix verified" },
  partly_fixed: { tone: "human", word: "Partly fixed" },
  needs_human: { tone: "human", word: "Needs a human" },
  not_attempted: { tone: "neutral", word: "Not fixed in this scan" },
  open: { tone: "neutral", word: "Open" },
};

/** The badge for an issue status. A status this page doesn't know yet (the API can be newer
 * than the web build) gets a neutral badge with the status spelled out, never a crash. */
export function clusterStatus(status: string): Label {
  return CLUSTER_STATUS[status] ?? { tone: "neutral", word: status.replace(/_/g, " ") };
}

export const VERDICT: Record<Verification["status"], { tone: Tone; word: string }> = {
  verified: { tone: "verified", word: "Verified" },
  rejected: { tone: "rejected", word: "Rejected" },
  needs_human: { tone: "human", word: "Needs a human" },
};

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
