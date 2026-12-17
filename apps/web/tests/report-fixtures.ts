import type { Cluster, Report, ScanSummary } from "@/lib/types";

/** A stored report in the shape the API returns; override what a test needs. */
export function report(over: Partial<Report> = {}): Report {
  return {
    origin: "ai",
    origin_note: null,
    ai_banner: null,
    partial_reason: null,
    summary: [{ text: "Two of three issues were corrected and held on re-inspection.", refs: ["c1"] }],
    score_before: 31,
    score_after: 96,
    score_method: "axe impact-weighted",
    score_note: null,
    issues: [
      {
        cluster_id: "c1",
        title: "Form fields missing labels",
        status: "fixed_verified",
        wcag_sc: ["1.3.1"],
        impact: "serious",
        explanation: "Two inputs had no label.",
        reason: null,
        confidence: "high",
        pages: ["http://site.test/"],
        refs: [],
        findings: [],
        fix_id: "f1",
      },
      {
        cluster_id: "c2",
        title: "Images missing alt text",
        status: "needs_human",
        wcag_sc: ["1.1.1"],
        impact: "serious",
        explanation: "One image has no text alternative.",
        reason: "alt text needs a person's judgment",
        confidence: "high",
        pages: ["http://site.test/"],
        refs: [],
        findings: [],
        fix_id: null,
      },
    ],
    verified_fixes: [
      { fix_id: "f1", cluster_id: "c1", patch_type: "html", attempts: 1, checks: ["axe:label"], still_open: [] },
    ],
    needs_human: [{ cluster_id: "c2", title: "Images missing alt text", reason: "alt text needs a person's judgment" }],
    next_steps: [{ text: "Write alt text for the hero image.", refs: ["c2"] }],
    pages_audited: ["http://site.test/"],
    pages_not_audited: [],
    manual_checklist: [
      { id: "captions", title: "Captions", wcag_sc: ["1.2.2"], why: "Only a person can judge caption accuracy.", triggered_by: [] },
    ],
    critic: { ran: true, passes: 1, revised: false, violations: [], dropped: [], note: null },
    disclaimer: "Automated testing finds some barriers, not all.",
    ...over,
  } as Report;
}

/** Every report state the inspector's file can be in, for the certificate test. */
export function reportStates(): { name: string; report: Report }[] {
  const base = report();
  return [
    { name: "AI narrative", report: base },
    { name: "template narrative", report: report({ origin: "deterministic", origin_note: "AI wording withheld" }) },
    { name: "partial", report: report({ partial_reason: "the request budget ran out" }) },
    {
      name: "every issue corrected (0 referrals)",
      report: report({
        issues: [base.issues[0]!],
        needs_human: [],
        next_steps: [],
      }),
    },
  ];
}

export const meta = {
  scanId: "3f9a12c4-0000-4000-8000-000000000000",
  startUrl: "http://site.test/",
  createdAt: "2026-12-16T14:02:00Z",
  finishedAt: "2026-12-16T14:05:00Z",
};

export const someCluster = (over: Partial<Cluster> = {}): Cluster =>
  ({
    id: "c1",
    title: "Form fields missing labels",
    root_cause: "inputs without labels",
    wcag_sc: ["1.3.1"],
    impact: "serious",
    source_agents: "auditor",
    page_count: 1,
    pages: ["http://site.test/"],
    selectors: ["#email"],
    priority: 1,
    status: "needs_human",
    status_reason: "a person must confirm the label wording",
    findings: [],
    proposals: [],
    ...over,
  }) as Cluster;

/** A scan as GET /api/me/scans lists it (dashboard, share page). */
export const scanSummary = (id: string, over: Partial<ScanSummary> = {}): ScanSummary => ({
  id,
  start_url: "https://site.test/forms/apply",
  status: "completed",
  page_budget: 5,
  score_before: 31,
  score_after: 96,
  tokens_used: 0,
  error: null,
  is_example: false,
  share_slug: `slug-${id.slice(0, 4)}`,
  created_at: "2026-12-16T14:02:00Z",
  started_at: null,
  finished_at: null,
  rescan_of: null,
  comparable: true,
  ...over,
});
