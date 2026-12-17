"use client";

import "@xyflow/react/dist/base.css";

import {
  type Edge as FlowEdge,
  Handle,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
} from "@xyflow/react";
import { memo, useMemo, useSyncExternalStore } from "react";

import { LIVE } from "@/lib/copy/inspection";
import {
  activeStopEdges,
  AGENTS,
  type AgentId,
  STOP_EDGES,
  type StopId,
  STOPS,
  stopStatus,
} from "@/lib/events/agents";
import type { AgentStatus } from "@/lib/events/reduce";
import { cx } from "@/lib/cx";
import { useReducedMotion } from "@/lib/use-reduced-motion";

type StopNodeData = {
  label: string;
  status: AgentStatus;
  inspectors: { name: string; status: AgentStatus }[];
  note?: string;
};
type StopNode = Node<StopNodeData, "stop">;

const NODE_W = 196;

/** The checkbox on the clipboard: filled and ticked when done, half-filled in progress. */
function Box({ status }: { status: AgentStatus }) {
  return (
    <svg width="22" height="22" viewBox="0 0 22 22" className="shrink-0">
      <rect
        x="1.5"
        y="1.5"
        width="19"
        height="19"
        fill={status === "done" ? "var(--ink)" : "var(--field)"}
        stroke="var(--ink)"
        strokeWidth="2"
      />
      {status === "done" && (
        <path d="M5.5 11.5l3.5 3.5 7-8" stroke="var(--field)" strokeWidth="2.5" fill="none" />
      )}
      {status === "active" && <path d="M2.5 19.5L19.5 2.5V19.5Z" fill="var(--ledger)" />}
      {status === "attention" && (
        <path d="M11 5v8M11 15.5v2" stroke="var(--stamp-red)" strokeWidth="2.5" />
      )}
    </svg>
  );
}

const MARK: Record<AgentStatus, string> = { idle: "·", active: "▸", done: "✓", attention: "!" };

const StopBox = memo(function StopBox({ data }: NodeProps<StopNode>) {
  return (
    <div
      style={{ width: NODE_W }}
      className={cx(
        "bg-field px-3 py-2 text-left",
        data.status === "active" ? "border-2 border-ink" : "border border-rule-strong",
      )}
    >
      {["l", "t"].map((id) => (
        <Handle key={id} id={id} type="target" position={id === "l" ? Position.Left : Position.Top} isConnectable={false} className="!opacity-0" />
      ))}
      <Handle id="d" type="target" position={Position.Bottom} isConnectable={false} className="!left-[70%] !opacity-0" />
      <Handle id="rt" type="target" position={Position.Right} isConnectable={false} className="!top-[70%] !opacity-0" />
      <div className="flex items-start gap-2">
        <Box status={data.status} />
        <div>
          <p className="text-sm leading-tight font-bold">{data.label}</p>
          <p className={cx("font-mono text-sm", data.status === "active" && "underline decoration-2 underline-offset-4")}>
            {LIVE.stopWord[data.status]}
          </p>
        </div>
      </div>
      <ul className="mt-1.5 flex flex-col text-sm leading-snug text-ink-soft">
        {data.inspectors.map((i) => (
          // Hanging indent: the mark has its own column, so a wrapped name lines up with the name.
          <li key={i.name} className="grid grid-cols-[1rem_minmax(0,1fr)]">
            <span className="font-mono">{MARK[i.status]}</span>
            <span className="min-w-0">{i.name}</span>
          </li>
        ))}
      </ul>
      {data.note && <p className="mt-1 text-sm leading-snug text-ink-soft italic">{data.note}</p>}
      {["r", "b"].map((id) => (
        <Handle key={id} id={id} type="source" position={id === "r" ? Position.Right : Position.Bottom} isConnectable={false} className="!opacity-0" />
      ))}
      <Handle id="u" type="source" position={Position.Top} isConnectable={false} className="!left-[70%] !opacity-0" />
      <Handle id="rs" type="source" position={Position.Right} isConnectable={false} className="!top-[30%] !opacity-0" />
    </div>
  );
});

const nodeTypes = { stop: StopBox };

// Phone layout stacks the stops, so each one starts below the previous stop's (estimated) height
// instead of a fixed step: Detect lists five inspectors, Triage one.
const STACK_GAP = 56;
function stopHeight(stop: (typeof STOPS)[number]): number {
  const lines = stop.agents.reduce((h, id) => h + ((AGENTS.find((a) => a.id === id)?.name.length ?? 0) > 18 ? 2 : 1), 0);
  return 80 + lines * 20 + (stop.id === "report" ? 44 : 0);
}
let stackTop = 0;
const STACK_Y = STOPS.map((stop) => {
  const y = stackTop;
  stackTop += stopHeight(stop) + STACK_GAP;
  return y;
});

const NARROW = "(max-width: 767px)";

function useNarrow(): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const mq = window.matchMedia(NARROW);
      mq.addEventListener("change", onChange);
      return () => mq.removeEventListener("change", onChange);
    },
    () => window.matchMedia(NARROW).matches,
    () => false,
  );
}

/** Handles for a route line: left to right on wide screens, top to bottom on phones; the
 * retry loop runs back along the other side. */
function handles(loop: boolean, vertical: boolean): { sourceHandle: string; targetHandle: string } {
  if (vertical) return loop ? { sourceHandle: "rs", targetHandle: "rt" } : { sourceHandle: "b", targetHandle: "t" };
  return loop ? { sourceHandle: "b", targetHandle: "d" } : { sourceHandle: "r", targetHandle: "l" };
}

/**
 * The inspection route on its clipboard. It is a picture only: the canvas is aria-hidden and
 * nothing inside it can take focus (no selection, dragging, panning, zooming, controls or
 * attribution link). Screen reader users get the same states once, from AgentList.
 */
export default function AgentGraph({
  agents,
  activeEdges,
}: {
  agents: Record<AgentId, AgentStatus>;
  activeEdges: string[];
}) {
  const reduced = useReducedMotion();
  const vertical = useNarrow();
  const nodes = useMemo<StopNode[]>(
    () =>
      STOPS.map((stop, n) => ({
        id: stop.id,
        type: "stop",
        position: vertical ? { x: 0, y: STACK_Y[n] ?? 0 } : { x: n * (NODE_W + 52), y: 0 },
        data: {
          label: LIVE.stops[stop.id],
          status: stopStatus(stop.id, agents),
          inspectors: stop.agents.map((id) => ({
            name: AGENTS.find((a) => a.id === id)!.name,
            status: agents[id],
          })),
          note: stop.id === "report" ? LIVE.revise : undefined,
        },
        draggable: false,
        selectable: false,
        focusable: false,
      })),
    [agents, vertical],
  );
  const live = useMemo(() => activeStopEdges(activeEdges), [activeEdges]);
  const edges = useMemo<FlowEdge[]>(
    () =>
      STOP_EDGES.map((e) => {
        const on = live.includes(e.id);
        return {
          id: e.id,
          source: e.from as StopId,
          target: e.to as StopId,
          ...handles(e.label !== undefined, vertical),
          label: e.label,
          animated: on && !reduced,
          focusable: false,
          selectable: false,
          style: {
            stroke: on ? "var(--ledger)" : "var(--rule-strong)",
            strokeWidth: on ? 2.5 : 1.5,
            strokeDasharray: e.label ? "5 4" : undefined,
          },
          labelStyle: { fill: "var(--ink-soft)", fontSize: 14 },
          labelBgStyle: { fill: "var(--paper)" },
        };
      }),
    [live, vertical, reduced],
  );

  return (
    <div aria-hidden="true" className={cx("w-full", vertical ? "h-[980px]" : "h-[300px]")}>
      <ReactFlow
        key={vertical ? "v" : "h"}
        style={{ background: "transparent" }}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.06, maxZoom: 1 }}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        disableKeyboardA11y
        panOnDrag={false}
        panOnScroll={false}
        zoomOnScroll={false}
        zoomOnPinch={false}
        zoomOnDoubleClick={false}
        preventScrolling={false}
        proOptions={{ hideAttribution: true }}
      />
    </div>
  );
}
