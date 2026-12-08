/** One sample event per type. Typed against the generated union, so a schema change that
 * breaks a payload breaks this file at `tsc`. */
import type { ScanEvent, ScanEventType } from "@/lib/types";

let id = 0;
const ts = "2026-12-02T10:00:00Z";
const U = "http://site.test/contact";

function ev<T extends ScanEvent>(e: Omit<T, "id" | "ts">): T {
  id += 1;
  return { ...e, id, ts } as T;
}

export const SAMPLES: Record<ScanEventType, ScanEvent> = {
  "scan.started": ev({ type: "scan.started", agent: "flow", payload: { url: "http://site.test/", page_budget: 2, ai: true } }),
  "step.started": ev({ type: "step.started", agent: "flow", payload: { step: "detect" } }),
  "step.finished": ev({ type: "step.finished", agent: "flow", payload: { step: "detect", seconds: 3.2 } }),
  "tool.started": ev({ type: "tool.started", agent: "auditor", payload: { tool: "run_axe", page: U } }),
  "tool.finished": ev({ type: "tool.finished", agent: "keyboard_navigator", payload: { tool: "keyboard_walk", page: U, stops: 12, issues: 1, ended_by: "cycle" } }),
  "tool.failed": ev({ type: "tool.failed", agent: "vision_inspector", payload: { tool: "capture_images", page: U, code: "page_timeout", message: "The page took too long to respond." } }),
  "crawl.planned": ev({ type: "crawl.planned", agent: "crawl_planner", payload: { origin: "crawl_planner", pages: ["http://site.test/", U] } }),
  "page.not_audited": ev({ type: "page.not_audited", agent: "flow", payload: { page: U, code: "page_load_failed", message: "The page could not be loaded." } }),
  "page.detected": ev({ type: "page.detected", agent: "flow", payload: { page: U, evidence: 7, dismissed: 1, agents_run: ["keyboard_navigator"], tool_errors: [] } }),
  "cluster.created": ev({ type: "cluster.created", agent: "auditor", payload: { clusters: 4, from_auditor: 4, evidence: 9 } }),
  "triage.selected": ev({ type: "triage.selected", agent: "triage_lead", payload: { selected: ["c1", "c2"], origin: "triage_lead" } }),
  "fix.prepared": ev({ type: "fix.prepared", agent: "fix_author", payload: { cluster_id: "c3", fixable: false, status: "needs_human", reason: "captions need a person", targets: 0 } }),
  "fix.proposed": ev({ type: "fix.proposed", agent: "fix_author", payload: { cluster_id: "c1", attempt: 1, patch_type: "html", edits: 2, wording_review: [] } }),
  "verify.started": ev({ type: "verify.started", agent: "verifier", payload: { cluster_id: "c1", attempt: 1 } }),
  "verify.finished": ev({ type: "verify.finished", agent: "verifier", payload: { cluster_id: "c1", attempt: 1, status: "verified", before: 2, after: 0, new: 0 } }),
  "fix.partly_fixed": ev({ type: "fix.partly_fixed", agent: "verifier", payload: { cluster_id: "c1", verified_kinds: ["label"], open_kinds: ["label-title-only"], reason: "fix verified for label; still open: label-title-only: no automatic fix yet" } }),
  "fix.retry": ev({ type: "fix.retry", agent: "flow", payload: { cluster_ids: ["c2"] } }),
  "fix.needs_human": ev({ type: "fix.needs_human", agent: "verifier", payload: { cluster_id: "c2", reason: "fix rejected 3 times" } }),
  "remediation.stopped": ev({ type: "remediation.stopped", agent: "flow", payload: { reason: "the LLM request budget for this scan is used up", issues: ["c4"] } }),
  "audit.final": ev({ type: "audit.final", agent: "verifier", payload: { pages: [0], score_before: 31, score_after: 96, downgraded: [], errors: [] } }),
  "report.drafted": ev({ type: "report.drafted", agent: "compliance_reporter", payload: { origin: "ai" } }),
  "critic.finished": ev({ type: "critic.finished", agent: "honesty_critic", payload: { passed: false, violations: [{ claim: "summary[0]", rule: "overclaim", explanation: "Too strong." }] } }),
  "report.revised": ev({ type: "report.revised", agent: "compliance_reporter", payload: {} }),
  "report.withheld": ev({ type: "report.withheld", agent: "honesty_critic", payload: { code: "honesty_failed", message: "The AI-written report used banned wording, so it was withheld." } }),
  "report.final": ev({ type: "report.final", agent: "honesty_critic", payload: { origin: "ai", critic_passes: 1, dropped: [], banned_hits: 0 } }),
  "agent.started": ev({ type: "agent.started", agent: "auditor", payload: { evidence: 9, pages: 1 } }),
  "agent.finished": ev({ type: "agent.finished", agent: "auditor", payload: { served_model: "gemini/x", attempts: 1, fallback: false, replayed: true } }),
  "agent.failed": ev({ type: "agent.failed", agent: "screen_reader_simulator", payload: { code: "llm_unavailable", message: "The AI providers could not be reached." } }),
  "llm.json_tail_ignored": ev({ type: "llm.json_tail_ignored", agent: "fix_author", payload: { attempt: 1, chars: 18 } }),
  "llm.invalid_output": ev({ type: "llm.invalid_output", agent: "fix_author", payload: { attempt: 1, code: "invalid_output", message: "The AI's answer did not match the expected format.", fields: ["fixes"] } }),
  "llm.unavailable": ev({ type: "llm.unavailable", agent: "auditor", payload: { family: "text", code: "llm_unavailable", message: "The AI providers could not be reached." } }),
  "llm.fallback": ev({ type: "llm.fallback", agent: "auditor", payload: { family: "text", requested: "a", served: "b" } }),
  "provider.exhausted": ev({ type: "provider.exhausted", agent: "auditor", payload: { provider: "gemini", model: "gemini/x", until: ts, code: "daily_quota", remaining: { text: ["groq/y"] } } }),
  "ai.unavailable": ev({ type: "ai.unavailable", agent: "flow", payload: { code: "llm_unavailable", message: "The AI providers could not be reached." } }),
  "budget.exceeded": ev({ type: "budget.exceeded", agent: "flow", payload: { kind: "tokens", used: 100, limit: 50 } }),
  "persist.failed": ev({ type: "persist.failed", agent: "flow", payload: { stage: "triage", code: "persist_failed", message: "Some progress could not be saved; it will be retried at the next step." } }),
  "scan.finished": ev({ type: "scan.finished", agent: "flow", payload: { status: "completed", pages: 1, clusters: 4, selected: 4, verified: 3, score_before: 31, score_after: 96, tokens: 1000, seconds: 40 } }),
  "scan.failed": ev({ type: "scan.failed", agent: "flow", payload: { code: "internal", message: "The scan failed unexpectedly." } }),
};

/** Re-number events in order (ids must increase for the reducer). */
export function sequence(...events: ScanEvent[]): ScanEvent[] {
  return events.map((e, n) => ({ ...e, id: n + 1 }) as ScanEvent);
}

export function step(name: string, finished = false): ScanEvent {
  return finished
    ? { ...SAMPLES["step.finished"], payload: { step: name, seconds: 1 } } as ScanEvent
    : { ...SAMPLES["step.started"], payload: { step: name } } as ScanEvent;
}
