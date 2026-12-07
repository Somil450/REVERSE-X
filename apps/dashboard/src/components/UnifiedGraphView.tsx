import { useMemo, useState } from "react";
import { Background, Controls, type Edge, type Node, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { ApplicationGraphNode, ApplicationRelationshipGraph } from "../types";

interface Props {
  graph: ApplicationRelationshipGraph | null | undefined;
}

const TYPE_STYLE: Record<string, { border: string; bg: string; layer: number }> = {
  domain: { border: "#22d3ee", bg: "#083344", layer: 0 },
  subdomain: { border: "#38bdf8", bg: "#0c4a6e", layer: 0 },
  external_dependency: { border: "#f59e0b", bg: "#451a03", layer: 0 },
  page: { border: "#34d399", bg: "#064e3b", layer: 1 },
  route: { border: "#10b981", bg: "#022c22", layer: 1 },
  ui_component: { border: "#818cf8", bg: "#1e1b4b", layer: 2 },
  user_action: { border: "#a78bfa", bg: "#2e1065", layer: 2 },
  api_endpoint: { border: "#f472b6", bg: "#500724", layer: 3 },
  request_schema: { border: "#fb7185", bg: "#4c0519", layer: 3 },
  response_schema: { border: "#fda4af", bg: "#4c0519", layer: 3 },
  app_state: { border: "#2dd4bf", bg: "#134e4a", layer: 4 },
  state_transition: { border: "#14b8a6", bg: "#042f2e", layer: 4 },
  business_rule: { border: "#facc15", bg: "#422006", layer: 5 },
  db_entity: { border: "#fb923c", bg: "#431407", layer: 5 },
};

export default function UnifiedGraphView({ graph }: Props) {
  const [selectedLayer, setSelectedLayer] = useState<string>("all");
  const [selectedNode, setSelectedNode] = useState<ApplicationGraphNode | null>(null);

  const layerOptions = useMemo(() => {
    if (!graph) return [];
    const counts: Record<string, number> = {};
    for (const n of graph.nodes) {
      counts[n.node_type] = (counts[n.node_type] ?? 0) + 1;
    }
    return Object.entries(counts).sort((a, b) => b[1] - a[1]);
  }, [graph]);

  const { flowNodes, flowEdges } = useMemo(() => {
    if (!graph || graph.nodes.length === 0) {
      return { flowNodes: [] as Node[], flowEdges: [] as Edge[] };
    }
    const filtered =
      selectedLayer === "all"
        ? graph.nodes.slice(0, 90)
        : graph.nodes.filter((n) => n.node_type === selectedLayer).slice(0, 90);
    const keepIds = new Set(filtered.map((n) => n.node_id));

    const layerCounts: Record<number, number> = {};
    const fNodes: Node[] = filtered.map((n) => {
      const st = TYPE_STYLE[n.node_type] ?? { border: "#475569", bg: "#0f172a", layer: 2 };
      const col = layerCounts[st.layer] ?? 0;
      layerCounts[st.layer] = col + 1;
      return {
        id: n.node_id,
        position: { x: 30 + (col % 6) * 230, y: 20 + st.layer * 130 + Math.floor(col / 6) * 58 },
        data: {
          label: `${n.node_type.toUpperCase()} · ${n.label.slice(0, 38)} [${n.epistemic_status}]`,
        },
        style: {
          background: st.bg,
          color: "#e2e8f0",
          border: `1px solid ${st.border}`,
          borderRadius: 8,
          fontSize: 10,
          padding: 6,
          width: 210,
        },
      };
    });

    const fEdges: Edge[] = graph.edges
      .filter((e) => keepIds.has(e.source_id) && keepIds.has(e.target_id))
      .slice(0, 140)
      .map((e) => ({
        id: e.edge_id,
        source: e.source_id,
        target: e.target_id,
        label: e.relationship,
        animated: e.epistemic_status === "observed",
        style: { stroke: e.epistemic_status === "inferred" ? "#facc15" : "#38bdf8" },
        labelStyle: { fill: "#cbd5e1", fontSize: 9 },
        labelBgStyle: { fill: "#0f172a" },
      }));

    return { flowNodes: fNodes, flowEdges: fEdges };
  }, [graph, selectedLayer]);

  if (!graph || graph.nodes.length === 0) {
    return (
      <div className="flex h-80 items-center justify-center rounded-lg border border-slate-800 bg-slate-950/60 text-sm text-slate-500">
        No unified application relationship graph captured yet.
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
        <button
          onClick={() => setSelectedLayer("all")}
          className={`rounded-full px-2.5 py-0.5 font-medium ${
            selectedLayer === "all"
              ? "bg-cyan-500 text-slate-950"
              : "border border-slate-700 bg-slate-950 text-slate-300"
          }`}
        >
          All ({graph.nodes.length})
        </button>
        {layerOptions.map(([kind, count]) => (
          <button
            key={kind}
            onClick={() => setSelectedLayer(kind)}
            className={`rounded-full px-2.5 py-0.5 font-mono ${
              selectedLayer === kind
                ? "bg-cyan-500 text-slate-950"
                : "border border-slate-700 bg-slate-950 text-slate-300"
            }`}
          >
            {kind}: {count}
          </button>
        ))}
      </div>

      <div className="h-96 w-full overflow-hidden rounded-lg border border-slate-800 bg-slate-950">
        <ReactFlow
          nodes={flowNodes}
          edges={flowEdges}
          fitView
          onNodeClick={(_, node) => {
            const match = graph.nodes.find((gn) => gn.node_id === node.id) ?? null;
            setSelectedNode(match);
          }}
        >
          <Background color="#1e293b" gap={18} />
          <Controls />
        </ReactFlow>
      </div>

      {selectedNode && (
        <div className="rounded-lg border border-cyan-500/40 bg-slate-950 p-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-mono font-semibold text-cyan-300">
              [{selectedNode.node_type}] {selectedNode.label}
            </span>
            <span className="rounded border border-slate-700 px-2 py-0.5 font-mono text-[11px] text-slate-300">
              {selectedNode.epistemic_status} · evidence refs: {selectedNode.evidence_refs.length}
            </span>
          </div>
          {selectedNode.evidence_refs.length > 0 && (
            <div className="mt-1 truncate font-mono text-[11px] text-slate-400">
              Refs: {selectedNode.evidence_refs.join(", ")}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
