import type { Tone } from "@/components/ui/StatusBadge";
import type { Cluster, Verification } from "@/lib/types";

export const CLUSTER_STATUS: Record<Cluster["status"], { tone: Tone; word: string }> = {
  fixed_verified: { tone: "verified", word: "Fix verified" },
  needs_human: { tone: "human", word: "Needs a human" },
  not_attempted: { tone: "neutral", word: "Not fixed in this scan" },
  open: { tone: "neutral", word: "Open" },
};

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
