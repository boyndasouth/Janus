"use client";

import dynamic from "next/dynamic";

import { AGENTS, type AgentId } from "@/lib/events/agents";
import type { AgentStatus } from "@/lib/events/reduce";

const AgentGraph = dynamic(() => import("./AgentGraph"), {
  ssr: false,
  loading: () => <div className="h-[230px]" />,
});

const idle = Object.fromEntries(AGENTS.map((a) => [a.id, "idle"])) as Record<AgentId, AgentStatus>;

/** The pipeline drawing for /how-it-works (aria-hidden; the page lists the agents in text). */
export function StaticGraph() {
  return <AgentGraph agents={idle} activeEdges={[]} showStatus={false} />;
}
