import { AGENTS, type AgentId } from "@/lib/events/agents";
import type { AgentStatus } from "@/lib/events/reduce";

import { STATUS_WORD } from "./agent-status";

/** The agent graph as text, for screen readers (the drawn graph is aria-hidden). */
export function AgentList({
  agents,
  notes,
}: {
  agents: Record<AgentId, AgentStatus>;
  notes: Partial<Record<AgentId, string>>;
}) {
  return (
    <ul className="sr-only" aria-label="Agents">
      {AGENTS.map((a) => (
        <li key={a.id}>
          {a.name}: {STATUS_WORD[agents[a.id]]}
          {notes[a.id] ? `. ${notes[a.id]}` : ""}
        </li>
      ))}
    </ul>
  );
}
