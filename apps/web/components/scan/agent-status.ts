import type { AgentStatus } from "@/lib/events/reduce";

export const STATUS_WORD: Record<AgentStatus, string> = {
  idle: "waiting",
  active: "working",
  done: "done",
  attention: "needs attention",
};
