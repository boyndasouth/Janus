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
import { memo, useMemo } from "react";

import { AGENTS, type AgentId, EDGES, LAYOUT } from "@/lib/events/agents";
import type { AgentStatus } from "@/lib/events/reduce";
import { cx } from "@/lib/cx";
import { useReducedMotion } from "@/lib/use-reduced-motion";

import { STATUS_WORD } from "./agent-status";

type AgentNodeData = { name: string; status: AgentStatus };
type AgentNode = Node<AgentNodeData, "agent">;

const STATUS_CLASS: Record<AgentStatus, string> = {
  idle: "border-rule bg-surface text-ink-soft",
  active: "border-accent bg-accent-soft text-ink agent-active",
  done: "border-verified bg-surface text-ink",
  attention: "border-human bg-human-soft text-ink",
};

const AgentBox = memo(function AgentBox({ data }: NodeProps<AgentNode>) {
  return (
    <div
      className={cx(
        "w-[150px] rounded-sm border-2 px-2.5 py-1.5 text-left shadow-[2px_2px_0_var(--rule)]",
        STATUS_CLASS[data.status],
      )}
    >
      <Handle id="l" type="target" position={Position.Left} isConnectable={false} className="!opacity-0" />
      <Handle id="t" type="target" position={Position.Top} isConnectable={false} className="!left-[30%] !opacity-0" />
      <Handle id="d" type="target" position={Position.Bottom} isConnectable={false} className="!left-[70%] !opacity-0" />
      <p className="text-[13px] leading-tight font-semibold">{data.name}</p>
      <p className="font-mono text-[11px] text-ink-soft">{STATUS_WORD[data.status]}</p>
      <Handle id="r" type="source" position={Position.Right} isConnectable={false} className="!opacity-0" />
      <Handle id="b" type="source" position={Position.Bottom} isConnectable={false} className="!left-[30%] !opacity-0" />
      <Handle id="u" type="source" position={Position.Top} isConnectable={false} className="!left-[70%] !opacity-0" />
    </div>
  );
});

const nodeTypes = { agent: AgentBox };

/**
 * The live agent graph. It is a picture only: the canvas is aria-hidden and nothing inside it
 * can take focus (no selection, dragging, panning, zooming, controls or attribution link).
 * Screen reader users get the same states once, from AgentList.
 */
export default function AgentGraph({
  agents,
  activeEdges,
}: {
  agents: Record<AgentId, AgentStatus>;
  activeEdges: string[];
}) {
  const reduced = useReducedMotion();
  const nodes = useMemo<AgentNode[]>(
    () =>
      AGENTS.map((a) => ({
        id: a.id,
        type: "agent",
        position: { x: LAYOUT[a.id][0] * 200, y: LAYOUT[a.id][1] * 92 },
        data: { name: a.name, status: agents[a.id] },
        draggable: false,
        selectable: false,
        focusable: false,
      })),
    [agents],
  );
  const edges = useMemo<FlowEdge[]>(
    () =>
      EDGES.map((e) => {
        const live = activeEdges.includes(e.id);
        return {
          id: e.id,
          source: e.from,
          target: e.to,
          sourceHandle: e.fromHandle ?? "r",
          targetHandle: e.toHandle ?? "l",
          label: e.label,
          animated: live && !reduced,
          focusable: false,
          selectable: false,
          style: {
            stroke: live ? "var(--accent)" : "var(--rule-strong)",
            strokeWidth: live ? 2.5 : 1.25,
            strokeDasharray: e.label ? "4 4" : undefined,
          },
          labelStyle: { fill: "var(--ink-soft)", fontSize: 11 },
          labelBgStyle: { fill: "var(--paper)" },
        };
      }),
    [activeEdges, reduced],
  );

  return (
    <div aria-hidden="true" className="h-[300px] w-full">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.08 }}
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
