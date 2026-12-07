import { useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Globe2, Layers, Pause, Play, ShieldAlert, XCircle } from "lucide-react";
import type { DiscoveredOrigin, JobWorkspace } from "../types";
import UnifiedGraphView from "./UnifiedGraphView";

interface Props {
  workspace: JobWorkspace | null;
  onJobControl: (jobId: string, action: "pause" | "resume" | "cancel") => Promise<void>;
  onAuthorizeOrigins: (jobId: string, origins: string[], resume: boolean) => Promise<void>;
}

export default function DeepExplorationPanel({
  workspace,
  onJobControl,
  onAuthorizeOrigins,
}: Props) {
  const [selectedHosts, setSelectedHosts] = useState<string[]>([]);
  const [authorizing, setAuthorizing] = useState(false);

  const disc = workspace?.discovery;
  const telemetry = disc?.telemetry;
  const origins: DiscoveredOrigin[] = disc?.discovered_origins ?? [];
  const pendingApprovalOrigins = useMemo(
    () => origins.filter((o) => o.approval_status === "pending_approval"),
    [origins]
  );
  const authorizedOrigins = useMemo(() => origins.filter((o) => o.authorized), [origins]);
  const failedPages = disc?.failed_pages ?? [];
  const pendingFrontier = disc?.pending_frontier ?? [];
  const routesCount = Object.keys(disc?.route_patterns ?? {}).length;

  const totalInteractive =
    telemetry?.interactive_elements_count ??
    (disc?.pages ?? []).reduce((sum, p) => sum + p.controls.length, 0);
  const apiCount = workspace?.network_report?.endpoints.length ?? 0;
  const stateCount =
    telemetry?.unique_states_count ?? disc?.unique_state_hashes.length ?? 0;

  const job = workspace?.job;
  const canPause =
    job &&
    ["VALIDATING", "EXPLORING", "LEARNING", "RECONSTRUCTING", "VERIFYING"].includes(job.status);
  const canResume = job && job.status === "PAUSED";
  const canCancel = job && !["COMPLETED", "FAILED", "CANCELLED"].includes(job.status);

  function toggleHost(host: string) {
    setSelectedHosts((prev) =>
      prev.includes(host) ? prev.filter((h) => h !== host) : [...prev, host]
    );
  }

  async function handleApproveSelected(resume: boolean) {
    if (!job || selectedHosts.length === 0) return;
    setAuthorizing(true);
    try {
      await onAuthorizeOrigins(job.id, selectedHosts, resume);
      setSelectedHosts([]);
    } finally {
      setAuthorizing(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">
            Deep Autonomous Exploration Workspace
          </h2>
          <p className="text-xs text-slate-400">
            Mode:{" "}
            <span className="font-mono text-cyan-300">{telemetry?.mode ?? "deep_scan"}</span> ·
            Strategy:{" "}
            <span className="font-mono text-cyan-300">
              {telemetry?.strategy ?? disc?.strategy ?? "priority"}
            </span>{" "}
            · Stop Reason:{" "}
            <span className="font-mono text-slate-300">{telemetry?.stop_reason ?? "—"}</span>
          </p>
        </div>

        {job && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="rounded-full border border-slate-700 bg-slate-950 px-3 py-1 font-mono text-cyan-300">
              {job.status} · {job.current_node}
            </span>
            {canPause && (
              <button
                onClick={() => void onJobControl(job.id, "pause")}
                className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-950/30 px-3 py-1.5 text-amber-200 hover:bg-amber-950/60"
              >
                <Pause className="h-3.5 w-3.5" />
                Pause
              </button>
            )}
            {canResume && (
              <button
                onClick={() => void onJobControl(job.id, "resume")}
                className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-950/30 px-3 py-1.5 text-emerald-200 hover:bg-emerald-950/60"
              >
                <Play className="h-3.5 w-3.5" />
                Resume
              </button>
            )}
            {canCancel && (
              <button
                onClick={() => void onJobControl(job.id, "cancel")}
                className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-950/30 px-3 py-1.5 text-rose-200 hover:bg-rose-950/60"
              >
                <XCircle className="h-3.5 w-3.5" />
                Stop
              </button>
            )}
          </div>
        )}
      </div>

      {/* Real Execution Metrics Grid */}
      <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-4 lg:grid-cols-6">
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Discovered URLs</div>
          <div className="mt-1 text-xl font-semibold">
            {telemetry?.discovered_urls_count ?? disc?.frontier?.length ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Explored Pages</div>
          <div className="mt-1 text-xl font-semibold text-emerald-300">
            {disc?.pages_visited ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Pending Queue</div>
          <div className="mt-1 text-xl font-semibold text-cyan-300">{pendingFrontier.length}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Failed Pages</div>
          <div className="mt-1 text-xl font-semibold text-amber-300">{failedPages.length}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Discovered Origins</div>
          <div className="mt-1 text-xl font-semibold">
            {origins.length}{" "}
            <span className="text-xs font-normal text-amber-300">
              ({pendingApprovalOrigins.length} awaiting)
            </span>
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Discovered APIs</div>
          <div className="mt-1 text-xl font-semibold text-pink-300">{apiCount}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Interactive Elements</div>
          <div className="mt-1 text-xl font-semibold">{totalInteractive}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">State / Route Coverage</div>
          <div className="mt-1 text-xl font-semibold">
            {stateCount} <span className="text-xs text-slate-400">/ {routesCount} patterns</span>
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Max Depth Reached</div>
          <div className="mt-1 text-xl font-semibold">{telemetry?.max_depth_reached ?? 0}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Actual Requests</div>
          <div className="mt-1 text-xl font-semibold">{telemetry?.requests_count ?? 0}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Elapsed / Concurrency</div>
          <div className="mt-1 text-xl font-semibold">
            {telemetry?.elapsed_seconds ?? 0}s{" "}
            <span className="text-xs text-slate-400">×{telemetry?.worker_concurrency ?? 1}</span>
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
          <div className="text-[11px] text-slate-400">Memory Usage</div>
          <div className="mt-1 text-xl font-semibold">
            {telemetry?.memory_mb ? `${telemetry.memory_mb} MB` : "—"}
          </div>
        </div>
      </div>

      {/* Cross-Domain & Multi-Origin Authorization Governance */}
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
              <ShieldAlert className="h-4 w-4 text-amber-400" />
              Domains Awaiting Authorization ({pendingApprovalOrigins.length})
            </h3>
            {pendingApprovalOrigins.length > 0 && (
              <div className="flex items-center gap-2 text-xs">
                <button
                  onClick={() => setSelectedHosts(pendingApprovalOrigins.map((o) => o.host))}
                  className="rounded border border-slate-700 px-2 py-1 text-slate-300 hover:border-cyan-500"
                >
                  Select All
                </button>
                <button
                  disabled={selectedHosts.length === 0 || authorizing}
                  onClick={() => void handleApproveSelected(true)}
                  className="rounded bg-cyan-500 px-2.5 py-1 font-medium text-slate-950 hover:bg-cyan-400 disabled:opacity-40"
                >
                  {authorizing ? "Approving..." : `Approve (${selectedHosts.length}) & Resume`}
                </button>
              </div>
            )}
          </div>

          <div className="max-h-64 space-y-2 overflow-y-auto text-xs">
            {pendingApprovalOrigins.map((orig) => (
              <label
                key={orig.origin}
                className="flex cursor-pointer items-start gap-3 rounded-lg border border-slate-800 bg-slate-950/70 p-3 hover:border-slate-700"
              >
                <input
                  type="checkbox"
                  checked={selectedHosts.includes(orig.host)}
                  onChange={() => toggleHost(orig.host)}
                  className="mt-0.5"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-amber-300">{orig.origin}</span>
                    <span className="rounded border border-slate-700 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                      {orig.category} · {orig.relationship}
                    </span>
                  </div>
                  {orig.source_pages.length > 0 && (
                    <div className="mt-1 truncate text-[11px] text-slate-400">
                      From: {orig.source_pages[0]}
                    </div>
                  )}
                </div>
              </label>
            ))}
            {pendingApprovalOrigins.length === 0 && (
              <p className="text-slate-500">
                No external domains awaiting user approval for this job.
              </p>
            )}
          </div>
        </section>

        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <h3 className="mb-3 inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
            <Globe2 className="h-4 w-4 text-emerald-400" />
            Authorized Origins ({authorizedOrigins.length})
          </h3>
          <div className="max-h-64 space-y-2 overflow-y-auto text-xs">
            {authorizedOrigins.map((orig) => (
              <div
                key={orig.origin}
                className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/70 p-3"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 font-mono text-emerald-300">
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">{orig.origin}</span>
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-400">
                    {orig.category} · {orig.relationship} · requests: {orig.request_count}
                  </div>
                </div>
              </div>
            ))}
            {authorizedOrigins.length === 0 && (
              <p className="text-slate-500">Run discovery to inspect active origins.</p>
            )}
          </div>
        </section>
      </div>

      {/* Unified Application Relationship Graph (React Flow) */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
        <h3 className="mb-3 inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
          <Layers className="h-4 w-4 text-cyan-400" />
          Unified Application Relationship Graph (Domains · Pages · UI · APIs · Schemas · Rules · DB)
        </h3>
        <UnifiedGraphView graph={workspace?.application_graph} />
      </section>

      {/* Pending Frontier & Failed Pages */}
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-200">
            Pending Exploration Queue ({pendingFrontier.length})
          </h3>
          <div className="max-h-56 space-y-1.5 overflow-y-auto font-mono text-xs">
            {pendingFrontier.slice(0, 50).map((f) => (
              <div key={f.canonical_url} className="rounded bg-slate-950 px-2.5 py-1.5 text-cyan-200">
                [d={f.depth} · {f.discovery_kind}] {f.url}
              </div>
            ))}
            {pendingFrontier.length === 0 && (
              <p className="font-sans text-slate-500">Exploration frontier is currently empty.</p>
            )}
          </div>
        </section>

        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <h3 className="mb-3 inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
            <AlertTriangle className="h-4 w-4 text-amber-400" />
            Non-Fatal Page Failures ({failedPages.length})
          </h3>
          <div className="max-h-56 space-y-1.5 overflow-y-auto text-xs">
            {failedPages.map((fp, idx) => (
              <div
                key={`${fp.url}-${idx}`}
                className="rounded border border-amber-500/30 bg-amber-950/20 p-2.5"
              >
                <div className="flex items-center justify-between font-mono text-amber-300">
                  <span>{fp.category}</span>
                  <span>{fp.status_code ?? "ERR"}</span>
                </div>
                <div className="truncate font-mono text-[11px] text-slate-300">{fp.url}</div>
                <div className="mt-0.5 text-[11px] text-slate-400">{fp.message}</div>
              </div>
            ))}
            {failedPages.length === 0 && (
              <p className="text-slate-500">No page failures recorded in this run.</p>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
