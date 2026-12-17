/** The ten agents (SPEC §6), the flow steps that run them, and the graph layout. */

export type AgentId =
  | "crawl_planner"
  | "auditor"
  | "keyboard_navigator"
  | "vision_inspector"
  | "screen_reader_simulator"
  | "triage_lead"
  | "fix_author"
  | "verifier"
  | "compliance_reporter"
  | "honesty_critic";

export type AgentInfo = { id: AgentId; name: string; role: string; crew: string };

export const AGENTS: AgentInfo[] = [
  { id: "crawl_planner", name: "Crawl Planner", crew: "Discovery", role: "Picks pages that cover the site's templates." },
  { id: "auditor", name: "Auditor", crew: "Detection", role: "Runs axe and groups findings by root cause." },
  { id: "keyboard_navigator", name: "Keyboard Navigator", crew: "Detection", role: "Tabs through the page: traps, unreachable controls, invisible focus." },
  { id: "vision_inspector", name: "Vision Inspector", crew: "Detection", role: "Looks at images: is the alt text accurate and useful?" },
  { id: "screen_reader_simulator", name: "Screen Reader Simulator", crew: "Detection", role: "Reads the accessibility tree: headings, landmarks, names." },
  { id: "triage_lead", name: "Triage Lead", crew: "Detection", role: "Ranks issues by impact, reach and effort; picks what to fix." },
  { id: "fix_author", name: "Fix Author", crew: "Remediation", role: "Writes minimal source fixes, native HTML first." },
  { id: "verifier", name: "Verifier", crew: "Remediation", role: "Applies each fix in a fresh browser and re-tests it." },
  { id: "compliance_reporter", name: "Compliance Reporter", crew: "Reporting", role: "Writes the report from the verified results." },
  { id: "honesty_critic", name: "Honesty Critic", crew: "Reporting", role: "Checks every claim against the data; no overclaiming." },
];

export const AGENT_IDS = new Set<string>(AGENTS.map((a) => a.id));

export function agentName(id: string): string {
  return AGENTS.find((a) => a.id === id)?.name ?? (id === "flow" ? "Janus" : id.replace(/_/g, " "));
}

/** Which agents work during each flow step. */
export const STEP_AGENTS: Record<string, AgentId[]> = {
  plan: ["crawl_planner"],
  detect: ["auditor", "keyboard_navigator", "vision_inspector", "screen_reader_simulator"],
  cluster: ["auditor"],
  triage: ["triage_lead"],
  prepare_fixes: ["fix_author"],
  author_fixes: ["fix_author"],
  verify_fixes: ["verifier"],
  final_audit: ["verifier"],
  write_report: ["compliance_reporter"],
  honesty_check: ["honesty_critic"],
};

export const STEP_LABELS: Record<string, string> = {
  plan: "Planning the crawl",
  detect: "Detecting problems",
  cluster: "Grouping findings",
  triage: "Triage",
  prepare_fixes: "Preparing fixes",
  author_fixes: "Writing fixes",
  verify_fixes: "Verifying fixes",
  final_audit: "Combined re-audit",
  write_report: "Writing the report",
  honesty_check: "Honesty check",
};

/** Handles: "r"/"l" for left-to-right hand-offs; "b"/"t" (down) and "u"/"d" (up) for the
 * two vertical loops (fix <-> verify, report <-> critic). */
export type Edge = {
  id: string;
  from: AgentId;
  to: AgentId;
  label?: string;
  fromHandle?: string;
  toHandle?: string;
};

export const EDGES: Edge[] = [
  ...(["keyboard_navigator", "vision_inspector", "screen_reader_simulator"] as const).map(
    (to) => ({ id: `crawl_planner-${to}`, from: "crawl_planner" as const, to }),
  ),
  ...(["keyboard_navigator", "vision_inspector", "screen_reader_simulator"] as const).map(
    (from) => ({ id: `${from}-auditor`, from, to: "auditor" as const }),
  ),
  { id: "auditor-triage_lead", from: "auditor", to: "triage_lead" },
  { id: "triage_lead-fix_author", from: "triage_lead", to: "fix_author" },
  { id: "fix_author-verifier", from: "fix_author", to: "verifier", fromHandle: "b", toHandle: "t" },
  { id: "verifier-fix_author", from: "verifier", to: "fix_author", label: "retry", fromHandle: "u", toHandle: "d" },
  { id: "verifier-compliance_reporter", from: "verifier", to: "compliance_reporter" },
  { id: "compliance_reporter-honesty_critic", from: "compliance_reporter", to: "honesty_critic", fromHandle: "b", toHandle: "t" },
  { id: "honesty_critic-compliance_reporter", from: "honesty_critic", to: "compliance_reporter", label: "revise", fromHandle: "u", toHandle: "d" },
];

/** Grid positions (column, row) for the graph: a left-to-right pipeline. */
export const LAYOUT: Record<AgentId, [number, number]> = {
  crawl_planner: [0, 1],
  keyboard_navigator: [1, 0],
  vision_inspector: [1, 1],
  screen_reader_simulator: [1, 2],
  auditor: [2, 1],
  triage_lead: [3, 1],
  fix_author: [4, 0.35],
  verifier: [4, 1.65],
  compliance_reporter: [5, 0.35],
  honesty_critic: [5, 1.65],
};

/** The inspection route (docs/DESIGN_INSPECTION.md §5): the ten agents grouped into five
 * numbered stops. The drawn route is aria-hidden; AgentList reads the same data as text. */
export type StopId = "detect" | "triage" | "draft" | "reinspect" | "report";

export const STOPS: { id: StopId; agents: AgentId[] }[] = [
  {
    id: "detect",
    agents: ["crawl_planner", "auditor", "keyboard_navigator", "vision_inspector", "screen_reader_simulator"],
  },
  { id: "triage", agents: ["triage_lead"] },
  { id: "draft", agents: ["fix_author"] },
  { id: "reinspect", agents: ["verifier"] },
  { id: "report", agents: ["compliance_reporter", "honesty_critic"] },
];

export function stopOf(agent: AgentId): StopId {
  return STOPS.find((s) => s.agents.includes(agent))!.id;
}

/** A stop is checked off when all its inspectors are done; it is in progress while any works;
 * a warning on any of them shows on the stop. */
export function stopStatus(
  stop: StopId,
  agents: Record<AgentId, "idle" | "active" | "done" | "attention">,
): "idle" | "active" | "done" | "attention" {
  const states = STOPS.find((s) => s.id === stop)!.agents.map((a) => agents[a]);
  if (states.includes("attention")) return "attention";
  if (states.includes("active")) return "active";
  if (states.every((s) => s === "done")) return "done";
  return states.some((s) => s === "done") ? "active" : "idle";
}

/** Route lines between stops; the dashed ones are the loops. */
export const STOP_EDGES: { id: string; from: StopId; to: StopId; label?: string }[] = [
  { id: "detect-triage", from: "detect", to: "triage" },
  { id: "triage-draft", from: "triage", to: "draft" },
  { id: "draft-reinspect", from: "draft", to: "reinspect" },
  { id: "reinspect-draft", from: "reinspect", to: "draft", label: "retry" },
  { id: "reinspect-report", from: "reinspect", to: "report" },
];

/** The agent hand-offs carrying work now, as route lines between different stops. */
export function activeStopEdges(agentEdges: string[]): string[] {
  const out = new Set<string>();
  for (const id of agentEdges) {
    const edge = EDGES.find((e) => e.id === id);
    if (!edge) continue;
    const from = stopOf(edge.from);
    const to = stopOf(edge.to);
    if (from !== to) out.add(`${from}-${to}`);
  }
  return [...out];
}
