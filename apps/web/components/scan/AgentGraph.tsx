"use client";

import "@xyflow/react/dist/base.css";

import {
  type Edge as FlowEdge,
  Handle,
  MarkerType,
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
  height: number;
  /** False on /how-it-works: no scan is running, so there is no state to show. */
  showStatus: boolean;
};
type StopNode = Node<StopNodeData, "stop">;

const NODE_W = 204;
const GAP = 40;
/** Route lines meet every card at its title, so they run straight whatever a card lists. */
const LINE_Y = 21;
/** How far the retry loop runs outside the cards, and the room it needs there. */
const LOOP_OFFSET = 22;
const LOOP_ROOM = 40;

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
      style={{ width: NODE_W, height: data.height }}
      className={cx(
        "bg-field px-3 py-2.5 text-left",
        data.status === "active" ? "border-2 border-ink" : "border border-rule-strong",
      )}
    >
      <Handle id="l" type="target" position={Position.Left} isConnectable={false} style={{ top: LINE_Y }} className="!opacity-0" />
      <Handle id="t" type="target" position={Position.Top} isConnectable={false} className="!opacity-0" />
      <Handle id="loop-in-b" type="target" position={Position.Bottom} isConnectable={false} className="!opacity-0" />
      <Handle id="loop-in-r" type="target" position={Position.Right} isConnectable={false} className="!opacity-0" />
      <div className="flex items-start gap-2">
        {data.showStatus && <Box status={data.status} />}
        <div>
          <p className="text-sm leading-tight font-bold">{data.label}</p>
          {data.showStatus && (
            <p className={cx("font-mono text-sm", data.status === "active" && "underline decoration-2 underline-offset-4")}>
              {LIVE.stopWord[data.status]}
            </p>
          )}
        </div>
      </div>
      <ul className="mt-2 flex flex-col text-sm leading-snug text-ink-soft">
        {data.inspectors.map((i) => (
          // Hanging indent: the mark has its own column, so the names line up.
          <li key={i.name} className={cx(data.showStatus && "grid grid-cols-[1rem_minmax(0,1fr)]")}>
            {data.showStatus && <span className="font-mono">{MARK[i.status]}</span>}
            <span className="min-w-0">{i.name}</span>
          </li>
        ))}
      </ul>
      {data.note && <p className="mt-1 text-sm leading-snug text-ink-soft italic">{data.note}</p>}
      <Handle id="r" type="source" position={Position.Right} isConnectable={false} style={{ top: LINE_Y }} className="!opacity-0" />
      <Handle id="b" type="source" position={Position.Bottom} isConnectable={false} className="!opacity-0" />
      <Handle id="loop-out-r" type="source" position={Position.Right} isConnectable={false} className="!opacity-0" />
    </div>
  );
});

const nodeTypes = { stop: StopBox };

/** Height a stop's card needs: title, state, one line per inspector, and the report's note. */
function stopHeight(stop: (typeof STOPS)[number], showStatus: boolean): number {
  return (showStatus ? 70 : 50) + stop.agents.length * 20 + (stop.id === "report" ? 44 : 0);
}

const STACK_GAP = 40;

/** Wide screens: one row of equal cards. Phones: a stack with equal gaps between the cards. */
function layout(vertical: boolean, showStatus: boolean) {
  const heights = STOPS.map((stop) => stopHeight(stop, showStatus));
  if (!vertical) {
    const height = Math.max(...heights);
    return {
      boxes: STOPS.map((_, n) => ({ x: n * (NODE_W + GAP), y: 0, height })),
      canvas: height + 2 * LOOP_ROOM,
    };
  }
  let y = 0;
  const boxes = heights.map((height) => {
    const box = { x: 0, y, height };
    y += height + STACK_GAP;
    return box;
  });
  return { boxes, canvas: y - STACK_GAP + 32 };
}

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
  if (vertical) return loop ? { sourceHandle: "loop-out-r", targetHandle: "loop-in-r" } : { sourceHandle: "b", targetHandle: "t" };
  return loop ? { sourceHandle: "b", targetHandle: "loop-in-b" } : { sourceHandle: "r", targetHandle: "l" };
}

/**
 * The inspection route on its clipboard. It is a picture only: the canvas is aria-hidden and
 * nothing inside it can take focus (no selection, dragging, panning, zooming, controls or
 * attribution link). Screen reader users get the same states once, from AgentList.
 */
export default function AgentGraph({
  agents,
  activeEdges,
  showStatus = true,
}: {
  agents: Record<AgentId, AgentStatus>;
  activeEdges: string[];
  showStatus?: boolean;
}) {
  const reduced = useReducedMotion();
  const vertical = useNarrow();
  const { boxes, canvas } = useMemo(() => layout(vertical, showStatus), [vertical, showStatus]);
  const nodes = useMemo<StopNode[]>(
    () =>
      STOPS.map((stop, n) => ({
        id: stop.id,
        type: "stop",
        position: { x: boxes[n]!.x, y: boxes[n]!.y },
        data: {
          label: LIVE.stops[stop.id],
          status: stopStatus(stop.id, agents),
          inspectors: stop.agents.map((id) => ({
            name: AGENTS.find((a) => a.id === id)!.name,
            status: agents[id],
          })),
          note: stop.id === "report" ? LIVE.revise : undefined,
          height: boxes[n]!.height,
          showStatus,
        },
        draggable: false,
        selectable: false,
        focusable: false,
      })),
    [agents, boxes, showStatus],
  );
  const live = useMemo(() => activeStopEdges(activeEdges), [activeEdges]);
  const edges = useMemo<FlowEdge[]>(
    () =>
      STOP_EDGES.map((e) => {
        const on = live.includes(e.id);
        const stroke = on ? "var(--ledger)" : "var(--rule-strong)";
        return {
          id: e.id,
          source: e.from as StopId,
          target: e.to as StopId,
          ...handles(e.label !== undefined, vertical),
          type: "smoothstep",
          pathOptions: { offset: LOOP_OFFSET, borderRadius: 6 },
          markerEnd: { type: MarkerType.ArrowClosed, color: stroke, width: 16, height: 16, markerUnits: "userSpaceOnUse" },
          label: e.label,
          animated: on && !reduced,
          focusable: false,
          selectable: false,
          style: {
            stroke,
            strokeWidth: on ? 2.5 : 1.5,
            strokeDasharray: e.label ? "5 4" : undefined,
          },
          labelStyle: { fill: "var(--ink-soft)", fontSize: 14 },
          labelBgStyle: { fill: "var(--field)" },
        };
      }),
    [live, vertical, reduced],
  );

  return (
    <div aria-hidden="true" className="w-full" style={{ height: canvas }}>
      <ReactFlow
        key={vertical ? "v" : "h"}
        style={{ background: "transparent" }}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.01, maxZoom: 1 }}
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
