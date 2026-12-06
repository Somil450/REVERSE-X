import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { SCAREResult } from "../types";

interface Props {
  results: SCAREResult[];
}

export default function IntelligenceCharts({ results }: Props) {
  if (results.length === 0) {
    return (
      <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-6 text-sm text-slate-500">
        No SCARE active learning experiments recorded yet.
      </div>
    );
  }

  const primary = results[0];
  const chartData = [
    { step: 0, entropy: primary.initial_entropy },
    ...primary.experiment_history.map((exp, idx) => ({
      step: idx + 1,
      entropy: exp.entropy_after,
    })),
  ];

  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-slate-800 bg-slate-950 p-4">
        <div className="mb-2 flex items-center justify-between text-xs text-slate-300">
          <span>
            Entropy Reduction — <span className="font-mono text-cyan-300">{primary.rule_target}</span>
          </span>
          <span className="font-mono text-slate-400">
            Stopping: {primary.stopping_reason} ({primary.interactions_used} probes)
          </span>
        </div>
        <div className="h-56 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis dataKey="step" stroke="#64748b" fontSize={11} />
              <YAxis stroke="#64748b" fontSize={11} />
              <Tooltip
                contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: 12 }}
              />
              <Line
                type="monotone"
                dataKey="entropy"
                stroke="#22d3ee"
                strokeWidth={2}
                dot={{ r: 3 }}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}
