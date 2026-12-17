import { LIVE } from "@/lib/copy/inspection";
import { AGENTS, type AgentId, STOPS, stopStatus } from "@/lib/events/agents";
import type { AgentStatus } from "@/lib/events/reduce";

import { STATUS_WORD } from "./agent-status";

/** The inspection route as text, for screen readers (the drawn route is aria-hidden): each
 * stop with its state, and each agent once with its own. */
export function AgentList({
  agents,
  notes,
}: {
  agents: Record<AgentId, AgentStatus>;
  notes: Partial<Record<AgentId, string>>;
}) {
  return (
    <ol className="sr-only" aria-label={LIVE.route}>
      {STOPS.map((stop) => (
        <li key={stop.id}>
          <span>
            {LIVE.stops[stop.id]}: {LIVE.stopWord[stopStatus(stop.id, agents)]}
          </span>
          <ul>
            {stop.agents.map((id) => (
              <li key={id}>
                {AGENTS.find((a) => a.id === id)!.name}: {STATUS_WORD[agents[id]]}
                {notes[id] ? `. ${notes[id]}` : ""}
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ol>
  );
}
