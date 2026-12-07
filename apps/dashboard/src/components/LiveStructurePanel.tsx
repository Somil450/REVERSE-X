import { ArrowRight, Database, FileCode2, Globe, Server } from "lucide-react";
import type { JobWorkspace } from "../types";

interface Props {
  workspace: JobWorkspace | null;
  onInspectFile: (path: string) => void;
}

export default function LiveStructurePanel({ workspace, onInspectFile }: Props) {
  const pages = workspace?.discovery?.pages ?? [];
  const techs = workspace?.discovery?.technologies ?? [];
  const endpoints = workspace?.network_report?.endpoints ?? [];
  const events = workspace?.network_report?.events ?? [];
  const deps = workspace?.network_report?.dependencies ?? [];
  const entities = workspace?.behavioral_ir?.entities ?? [];
  const genFiles = new Set(workspace?.generated_files ?? []);

  const fileMappings: Array<{ layer: string; sourceCount: string; targetFiles: string[] }> = [
    {
      layer: "Frontend UI & Routes",
      sourceCount: `${pages.length} page(s), ${techs.length} tech markers`,
      targetFiles: ["frontend/src/App.tsx", "frontend/src/api/client.ts", "frontend/src/styles/theme.css"],
    },
    {
      layer: "Backend Endpoints & Logic",
      sourceCount: `${endpoints.length} endpoint(s), ${events.length} HTTP capture(s)`,
      targetFiles: ["backend/routes.py", "backend/services.py", "backend/schemas.py", "openapi.json"],
    },
    {
      layer: "Inferred Database & Relations",
      sourceCount: `${entities.length} table(s), ${deps.length} dependency edge(s)`,
      targetFiles: ["backend/models.py", "backend/migrations/001_initial.sql", "backend/er_diagram.md", "backend/seed.py"],
    },
  ];

  return (
    <div className="space-y-6">
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
              Live Extracted Architecture & Trace Provenance
            </h2>
            <p className="text-xs text-slate-400">
              Every synthesized file traces directly to these browser-observed pages, HTTP captures, and inferred DB schemas.
            </p>
          </div>
          <span className="rounded-full border border-emerald-500/30 bg-emerald-950/30 px-3 py-1 font-mono text-[11px] text-emerald-300">
            Evidence Records: {workspace?.evidence.length ?? 0}
          </span>
        </div>

        <div className="grid gap-4 lg:grid-cols-3">
          {/* Tier 1: Frontend */}
          <div className="rounded-lg border border-slate-800 bg-slate-950/80 p-4">
            <div className="mb-3 flex items-center gap-2 text-xs font-semibold text-cyan-300">
              <Globe className="h-4 w-4" />
              1. Frontend UI Structure ({pages.length} Pages)
            </div>
            {techs.length > 0 && (
              <div className="mb-3 flex flex-wrap gap-1.5">
                {techs.map((t) => (
                  <span
                    key={t.name}
                    className="rounded border border-cyan-500/30 bg-cyan-950/30 px-2 py-0.5 text-[10px] font-medium text-cyan-200"
                  >
                    {t.name}
                  </span>
                ))}
              </div>
            )}
            <div className="max-h-72 space-y-2 overflow-y-auto pr-1 text-xs">
              {pages.map((p) => (
                <div key={p.state_hash} className="rounded border border-slate-800 bg-slate-900/60 p-2.5">
                  <div className="flex items-center justify-between font-mono text-[11px] text-slate-200">
                    <span className="truncate font-semibold">{p.route_path || "/"}</span>
                    <span className="text-slate-500">{p.controls.length} controls</span>
                  </div>
                  <div className="truncate text-[11px] text-slate-400" title={p.url}>
                    {p.title || p.url}
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {p.controls.slice(0, 6).map((c) => (
                      <span
                        key={c.control_id}
                        className="rounded bg-slate-950 px-1.5 py-0.5 font-mono text-[10px] text-slate-300"
                      >
                        {c.kind}: {c.name || c.selector}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
              {pages.length === 0 && (
                <div className="text-slate-500">Run analysis to crawl target frontend pages.</div>
              )}
            </div>
          </div>

          {/* Tier 2: Backend */}
          <div className="rounded-lg border border-slate-800 bg-slate-950/80 p-4">
            <div className="mb-3 flex items-center gap-2 text-xs font-semibold text-emerald-300">
              <Server className="h-4 w-4" />
              2. Backend APIs & Captures ({endpoints.length} Routes · {events.length} Calls)
            </div>
            <div className="max-h-72 space-y-2 overflow-y-auto pr-1 text-xs">
              {endpoints.map((ep) => (
                <div key={ep.endpoint_id} className="rounded border border-slate-800 bg-slate-900/60 p-2.5">
                  <div className="flex items-center justify-between font-mono text-[11px]">
                    <span className="font-semibold text-emerald-300">
                      {ep.method} {ep.path_template}
                    </span>
                    <span className="text-slate-400">×{ep.observed_count}</span>
                  </div>
                  {ep.base_url && (
                    <div className="truncate font-mono text-[10px] text-slate-500">{ep.base_url}</div>
                  )}
                  <div className="mt-1 text-[11px] text-slate-400">
                    Statuses: {ep.status_codes.join(", ") || "—"}
                    {ep.correlated_action_labels.length > 0 && (
                      <span className="ml-2 text-cyan-400/80">
                        · UI: {ep.correlated_action_labels[0]}
                      </span>
                    )}
                  </div>
                </div>
              ))}
              {events.slice(0, 8).map((ev) => (
                <div
                  key={ev.event_id}
                  className="rounded border border-slate-800/70 bg-slate-950 p-2 font-mono text-[10px]"
                >
                  <div className="flex justify-between text-slate-300">
                    <span>
                      [{ev.status_code}] {ev.method} {ev.path}
                    </span>
                    <span className="text-slate-500">{ev.latency_ms.toFixed(0)}ms</span>
                  </div>
                  {ev.response_body != null && (
                    <div className="mt-0.5 truncate text-slate-500">
                      resp: {JSON.stringify(ev.response_body)}
                    </div>
                  )}
                </div>
              ))}
              {endpoints.length === 0 && events.length === 0 && (
                <div className="text-slate-500">No backend HTTP/GraphQL calls observed yet.</div>
              )}
            </div>
          </div>

          {/* Tier 3: Database */}
          <div className="rounded-lg border border-slate-800 bg-slate-950/80 p-4">
            <div className="mb-3 flex items-center gap-2 text-xs font-semibold text-amber-300">
              <Database className="h-4 w-4" />
              3. Inferred Database Tables ({entities.length} Entities)
            </div>
            <div className="max-h-72 space-y-2 overflow-y-auto pr-1 text-xs">
              {entities.map((ent) => (
                <div key={ent.entity_id} className="rounded border border-slate-800 bg-slate-900/60 p-2.5">
                  <div className="font-mono text-[11px] font-semibold text-amber-300">
                    TABLE {ent.name}
                  </div>
                  <div className="mt-1.5 space-y-0.5 font-mono text-[10px]">
                    {ent.fields.map((f) => (
                      <div key={f.name} className="flex justify-between text-slate-300">
                        <span>
                          {f.name}
                          {f.required ? " *" : ""}
                        </span>
                        <span className="text-slate-500">{f.field_type}</span>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
              {deps.length > 0 && (
                <div className="rounded border border-slate-800 bg-slate-950 p-2 text-[10px]">
                  <div className="mb-1 font-semibold uppercase text-slate-400">API / DB Relations</div>
                  {deps.map((d, i) => (
                    <div key={i} className="font-mono text-slate-300">
                      {d.source_endpoint} → {d.target_endpoint} ({d.relationship})
                    </div>
                  ))}
                </div>
              )}
              {entities.length === 0 && (
                <div className="text-slate-500">No persisted entities inferred from API shapes yet.</div>
              )}
            </div>
          </div>
        </div>

        {/* Mapping strip proving traced structures -> reconstructed source files */}
        <div className="mt-4 rounded-lg border border-slate-800 bg-slate-950/90 p-3">
          <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Observed Trace → Reconstructed Source Verification Map (click any file to inspect code)
          </div>
          <div className="space-y-2 text-xs">
            {fileMappings.map((m) => (
              <div
                key={m.layer}
                className="flex flex-wrap items-center gap-2 rounded border border-slate-800/80 bg-slate-900/40 px-3 py-2"
              >
                <span className="font-medium text-slate-200">{m.layer}</span>
                <span className="font-mono text-[11px] text-slate-400">({m.sourceCount})</span>
                <ArrowRight className="h-3.5 w-3.5 text-cyan-400" />
                <div className="flex flex-wrap gap-1.5">
                  {m.targetFiles
                    .filter((tf) => genFiles.size === 0 || genFiles.has(tf))
                    .map((tf) => (
                      <button
                        key={tf}
                        type="button"
                        onClick={() => onInspectFile(tf)}
                        className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[11px] text-cyan-300 hover:border-cyan-500 hover:bg-cyan-950/30"
                      >
                        <FileCode2 className="h-3 w-3" />
                        {tf}
                      </button>
                    ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>
    </div>
  );
}
