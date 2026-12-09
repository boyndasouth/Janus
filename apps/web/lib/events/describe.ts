/** One plain sentence per event for the timeline. Chatty events (tool/agent starts) return
 * null and are not shown. Payload fields may be missing on rows written by older versions. */
import type { ScanEvent } from "../types";
import { agentName, STEP_LABELS } from "./agents";

export type Line = { text: string; kind: "step" | "good" | "bad" | "human" | "info" };

const plural = (n: number | null | undefined, one: string, many = `${one}s`) =>
  `${n ?? 0} ${(n ?? 0) === 1 ? one : many}`;

/** "/contact" for a page URL; page indexes become "page N". */
export function pageLabel(page: string | number | null | undefined): string {
  if (page === null || page === undefined) return "the page";
  if (typeof page === "number") return `page ${page + 1}`;
  try {
    const url = new URL(page);
    return url.pathname === "/" ? url.host : url.pathname;
  } catch {
    return page;
  }
}

const TOOL_LABELS: Record<string, string> = {
  run_axe: "axe checks",
  aria_snapshot: "accessibility tree",
  keyboard_walk: "keyboard walk",
  capture_images: "image capture",
  crawl: "crawl",
  element_snapshots: "element snapshot",
  reaudit_page: "re-audit",
  "open_page:axe": "page load",
  "open_page:keyboard": "page load",
  "open_page:images": "page load",
};

type Titles = Record<string, string>;

function issue(id: string, titles: Titles): string {
  return titles[id] ? `“${titles[id]}”` : `issue ${id}`;
}

export function describeEvent(event: ScanEvent, titles: Titles = {}): Line | null {
  const who = agentName(event.agent);
  switch (event.type) {
    case "scan.started":
      return {
        kind: "info",
        text: `Scan started: up to ${plural(event.payload.page_budget, "page")} of ${pageLabel(event.payload.url)}.`,
      };
    case "scan.finished": {
      const p = event.payload;
      const score =
        p.score_before != null && p.score_after != null
          ? ` Score ${p.score_before} → ${p.score_after}.`
          : p.score_before != null
            ? ` Score ${p.score_before}.`
            : "";
      return {
        kind: p.status === "completed" ? "good" : "human",
        text: `Scan ${p.status}: ${plural(p.verified, "fix", "fixes")} verified.${score}`,
      };
    }
    case "scan.failed":
      return { kind: "bad", text: event.payload.message };
    case "ai.unavailable":
      return { kind: "human", text: `${event.payload.message} Showing automated checks.` };
    case "budget.exceeded":
      return { kind: "human", text: `The scan's ${event.payload.kind} budget ran out; results are partial.` };
    case "step.started":
      return { kind: "step", text: STEP_LABELS[event.payload.step] ?? event.payload.step };
    case "tool.finished": {
      const p = event.payload;
      const where = pageLabel(p.page);
      switch (p.tool) {
        case "run_axe":
          return { kind: "info", text: `${who}: axe found ${plural(p.violations, "problem type")} on ${where}.` };
        case "keyboard_walk":
          return {
            kind: "info",
            text:
              `${who}: ${plural(p.stops, "focus stop")} on ${where}, ${plural(p.issues, "issue")}.` +
              (p.ended_by === "time_limit" ? " The walk stopped early at its time limit (a very large page)." : ""),
          };
        case "aria_snapshot":
          return { kind: "info", text: `${who}: read ${where}: ${plural(p.headings, "heading")}, ${plural(p.issues, "issue")}.` };
        case "capture_images":
          return { kind: "info", text: `${who}: captured ${p.captured ?? 0} of ${plural(p.images, "image")} on ${where}.` };
        case "crawl":
          return { kind: "info", text: `${who}: found ${plural(p.candidates, "candidate page")}.` };
        default:
          return null;
      }
    }
    case "tool.failed":
      return {
        kind: "bad",
        text: `${who}: ${TOOL_LABELS[event.payload.tool] ?? event.payload.tool} failed on ${pageLabel(event.payload.page)}. ${event.payload.message}`,
      };
    case "crawl.planned":
      return event.payload.origin === "previous_scan"
        ? { kind: "info", text: `Re-scan: auditing the same ${plural(event.payload.pages.length, "page")} as the earlier scan: ${event.payload.pages.map(pageLabel).join(", ")}.` }
        : { kind: "info", text: `${who} chose ${plural(event.payload.pages.length, "page")}: ${event.payload.pages.map(pageLabel).join(", ")}.` };
    case "page.not_audited":
      return { kind: "human", text: `${pageLabel(event.payload.page)} was not audited. ${event.payload.message}` };
    case "page.detected":
      return { kind: "info", text: `${pageLabel(event.payload.page)}: ${plural(event.payload.evidence, "finding")}.` };
    case "cluster.created":
      return { kind: "info", text: `${who} grouped the findings into ${plural(event.payload.clusters, "issue")}.` };
    case "triage.selected":
      return { kind: "info", text: `${who} picked ${plural(event.payload.selected.length, "issue")} to fix first.` };
    case "fix.prepared":
      return event.payload.fixable
        ? null
        : { kind: "human", text: `${issue(event.payload.cluster_id, titles)} goes to a person: ${event.payload.reason ?? "it cannot be fixed automatically"}.` };
    case "remediation.stopped":
      return { kind: "human", text: `Fixing stopped early: ${event.payload.reason}.` };
    case "fix.needs_human":
      return { kind: "human", text: `${issue(event.payload.cluster_id, titles)} needs a person: ${event.payload.reason ?? "see the issue"}.` };
    case "fix.partly_fixed": {
      const p = event.payload;
      const open = p.open_kinds.length ? `; still open for a person: ${p.open_kinds.join(", ")}` : "";
      const done = p.verified_kinds.length ? ` for ${p.verified_kinds.join(", ")}` : "";
      return { kind: "human", text: `${issue(p.cluster_id, titles)} is partly fixed: the fix was verified${done}${open}.` };
    }
    case "fix.proposed":
      return { kind: "info", text: `${who} proposed fix #${event.payload.attempt} for ${issue(event.payload.cluster_id, titles)} (${plural(event.payload.edits, "edit")}).` };
    case "verify.started":
      return null;
    case "verify.finished": {
      const p = event.payload;
      const word = p.status === "verified" ? "verified" : p.status === "rejected" ? "rejected" : "needs a person";
      const news = p.new ? `, ${plural(p.new, "new problem")}` : "";
      return {
        kind: p.status === "verified" ? "good" : p.status === "rejected" ? "bad" : "human",
        text: `${who}: fix #${p.attempt} for ${issue(p.cluster_id, titles)} ${word} (violations ${p.before} → ${p.after}${news}).`,
      };
    }
    case "fix.retry":
      return event.payload.reason === "declined"
        ? { kind: "info", text: `Issues the Fix Author declined go once to the next AI model (${plural(event.payload.cluster_ids.length, "issue")}).` }
        : { kind: "info", text: `Rejected fixes go back to the Fix Author with the reason (${plural(event.payload.cluster_ids.length, "issue")}).` };
    case "audit.final": {
      const p = event.payload;
      if (p.errors.length) return { kind: "human", text: `${who}: the combined re-audit could not run on every page.` };
      const score = p.score_before != null && p.score_after != null ? ` Score ${p.score_before} → ${p.score_after}.` : "";
      const down = p.downgraded.length ? ` ${plural(p.downgraded.length, "fix", "fixes")} failed together and went to a person.` : "";
      return { kind: "info", text: `${who}: re-audited with every verified fix applied.${score}${down}` };
    }
    case "report.drafted":
      return event.payload.origin === "ai"
        ? { kind: "info", text: `${who} drafted the report.` }
        : { kind: "info", text: `The report was written from templates${event.payload.reason ? `: ${event.payload.reason}` : "."}` };
    case "critic.finished":
      return event.payload.passed
        ? { kind: "good", text: `${who}: every claim checks out.` }
        : { kind: "human", text: `${who} flagged ${plural(event.payload.violations.length, "claim")}.` };
    case "report.revised":
      return { kind: "info", text: `${who} revised the flagged claims.` };
    case "report.withheld":
      return { kind: "human", text: event.payload.message };
    case "report.final":
      return { kind: "good", text: "The report is ready." };
    case "agent.failed":
      return { kind: "bad", text: `${who}: ${event.payload.message ?? "this step failed"}` };
    case "llm.invalid_output":
      return { kind: "info", text: `${who}: the AI's answer did not match the expected format (try ${event.payload.attempt}).` };
    case "llm.json_tail_ignored":
      return { kind: "info", text: `${who}: ignored stray characters after a complete answer; it was checked as usual.` };
    case "llm.unavailable":
      return { kind: "bad", text: `${who}: ${event.payload.message}` };
    case "llm.fallback":
      return { kind: "info", text: `${who}: switched to a fallback model.` };
    case "provider.exhausted":
      return { kind: "info", text: `An AI provider reached its daily quota; continuing with the others.` };
    case "persist.failed":
      return { kind: "info", text: event.payload.message };
    case "step.finished":
    case "tool.started":
    case "agent.started":
    case "agent.finished":
      return null;
    default:
      return null;
  }
}
