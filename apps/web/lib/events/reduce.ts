/** Live scan state, derived only from events (pure, so it is easy to test and replay). */
import type { ScanEvent } from "../types";
import { AGENT_IDS, type AgentId, AGENTS, EDGES, STEP_AGENTS } from "./agents";

export type AgentStatus = "idle" | "active" | "done" | "attention";
export type VerifyStatus = "verified" | "partly_fixed" | "rejected" | "needs_human";

export type LiveState = {
  lastId: number;
  agents: Record<AgentId, AgentStatus>;
  /** Why an agent needs attention (it failed, or AI was unavailable and code took over). */
  notes: Partial<Record<AgentId, string>>;
  step: string | null;
  /** Edges carrying work right now (hand-offs into the active agents). */
  activeEdges: string[];
  fixes: Record<string, VerifyStatus>;
  scoreBefore: number | null;
  scoreAfter: number | null;
  status: "waiting" | "running" | "completed" | "partial" | "failed";
  failure: string | null;
  aiUnavailable: string | null;
};

export function initialState(): LiveState {
  return {
    lastId: 0,
    agents: Object.fromEntries(AGENTS.map((a) => [a.id, "idle"])) as Record<AgentId, AgentStatus>,
    notes: {},
    step: null,
    activeEdges: [],
    fixes: {},
    scoreBefore: null,
    scoreAfter: null,
    status: "waiting",
    failure: null,
    aiUnavailable: null,
  };
}

function setAgents(state: LiveState, ids: AgentId[], status: AgentStatus): LiveState["agents"] {
  const agents = { ...state.agents };
  for (const id of ids) {
    if (agents[id] === "attention" && status !== "active") continue; // keep the warning
    agents[id] = status;
  }
  return agents;
}

function edgesInto(targets: AgentId[], state: LiveState): string[] {
  return EDGES.filter(
    (e) => targets.includes(e.to) && state.agents[e.from] !== "idle" && !targets.includes(e.from),
  ).map((e) => e.id);
}

function finalStatus(status: string | null | undefined): LiveState["status"] {
  return status === "completed" || status === "partial" || status === "failed" ? status : "completed";
}

/** Apply one event. Events at or below `lastId` are ignored (replays after a reconnect). */
export function reduceScan(state: LiveState, event: ScanEvent): LiveState {
  if (event.id <= state.lastId) return state;
  const next: LiveState = { ...state, lastId: event.id };
  const agent = AGENT_IDS.has(event.agent) ? (event.agent as AgentId) : null;
  switch (event.type) {
    case "scan.started":
      return { ...next, status: "running" };
    case "step.started": {
      const ids = STEP_AGENTS[event.payload.step] ?? [];
      const prev = state.step ? (STEP_AGENTS[state.step] ?? []) : [];
      const done = setAgents(next, prev.filter((id) => !ids.includes(id)), "done");
      const withDone = { ...next, agents: done };
      return {
        ...withDone,
        status: "running",
        step: event.payload.step,
        agents: setAgents(withDone, ids, "active"),
        activeEdges: edgesInto(ids, withDone),
      };
    }
    case "step.finished": {
      const ids = STEP_AGENTS[event.payload.step] ?? [];
      return { ...next, agents: setAgents(next, ids, "done"), activeEdges: [] };
    }
    case "agent.failed":
      if (!agent) return next;
      return {
        ...next,
        agents: { ...next.agents, [agent]: "attention" },
        notes: { ...next.notes, [agent]: event.payload.message ?? "This agent's step failed." },
      };
    case "tool.failed":
      if (!agent) return next;
      return {
        ...next,
        agents: { ...next.agents, [agent]: "attention" },
        notes: { ...next.notes, [agent]: event.payload.message },
      };
    case "ai.unavailable":
      return { ...next, aiUnavailable: event.payload.message };
    case "verify.finished":
      return { ...next, fixes: { ...next.fixes, [event.payload.cluster_id]: event.payload.status } };
    case "fix.needs_human":
      return { ...next, fixes: { ...next.fixes, [event.payload.cluster_id]: "needs_human" } };
    case "fix.partly_fixed":
      return { ...next, fixes: { ...next.fixes, [event.payload.cluster_id]: "partly_fixed" } };
    case "audit.final":
      return {
        ...next,
        scoreBefore: event.payload.score_before ?? next.scoreBefore,
        scoreAfter: event.payload.score_after ?? next.scoreAfter,
      };
    case "scan.finished":
      return {
        ...next,
        status: finalStatus(event.payload.status),
        step: null,
        activeEdges: [],
        agents: Object.fromEntries(
          Object.entries(next.agents).map(([id, s]) => [id, s === "active" ? "done" : s]),
        ) as LiveState["agents"],
        scoreBefore: event.payload.score_before ?? next.scoreBefore,
        scoreAfter: event.payload.score_after ?? next.scoreAfter,
      };
    case "scan.failed":
      return { ...next, status: "failed", step: null, activeEdges: [], failure: event.payload.message };
    default:
      return next;
  }
}

/** Apply the stream's final status (the `end` event), in case scan.finished was missed. */
export function endScan(state: LiveState, status: string | null): LiveState {
  if (state.status === "completed" || state.status === "partial" || state.status === "failed") {
    return state;
  }
  return { ...state, status: finalStatus(status), step: null, activeEdges: [] };
}

export function fixCounts(state: LiveState): Record<VerifyStatus, number> {
  const counts: Record<VerifyStatus, number> = { verified: 0, partly_fixed: 0, rejected: 0, needs_human: 0 };
  for (const status of Object.values(state.fixes)) counts[status] += 1;
  return counts;
}
