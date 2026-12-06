import { Background, Controls, type Edge, type Node, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { BehavioralIR } from "../types";

interface Props {
  ir: BehavioralIR | null;
}

export default function StateGraphView({ ir }: Props) {
  if (!ir || ir.states.length === 0) {
    return (
      <div className="flex h-72 items-center justify-center rounded-lg border border-slate-800 bg-slate-950/60 text-sm text-slate-500">
        No state transitions observed yet. Run an analysis job to build the Behavioral IR graph.
      </div>
    );
  }

  const nodes: Node[] = ir.states.map((st, idx) => ({
    id: st.state_id,
    position: { x: 40 + (idx % 3) * 260, y: 40 + Math.floor(idx / 3) * 140 },
    data: {
      label: `${st.is_initial ? "[INIT] " : ""}${st.label || st.route_path} (${st.state_id.slice(0, 6)})`,
    },
    style: {
      background: st.is_initial ? "#083344" : "#0f172a",
      color: "#e2e8f0",
      border: st.is_initial ? "1px solid #22d3ee" : "1px solid #334155",
      borderRadius: 8,
      fontSize: 12,
      padding: 8,
      width: 220,
    },
  }));

  const edges: Edge[] = ir.transitions.map((tr) => ({
    id: tr.transition_id,
    source: tr.source_state,
    target: tr.target_state,
    label: tr.endpoint_signature ?? tr.trigger_action,
    animated: true,
    style: { stroke: "#38bdf8" },
    labelStyle: { fill: "#cbd5e1", fontSize: 10 },
    labelBgStyle: { fill: "#0f172a" },
  }));

  return (
    <div className="h-80 w-full overflow-hidden rounded-lg border border-slate-800 bg-slate-950">
      <ReactFlow nodes={nodes} edges={edges} fitView>
        <Background color="#1e293b" gap={18} />
        <Controls />
      </ReactFlow>
    </div>
  );
}
