import { useEffect, useState } from "react";
import { Activity, ShieldCheck, Cpu, Play, Plus } from "lucide-react";

interface HealthStatus {
  status: string;
  app_name: string;
  environment: string;
  database: string;
}

interface Project {
  id: string;
  name: string;
  target_url: string;
  description: string;
  created_at: string;
}

interface AnalysisJob {
  id: string;
  project_id: string;
  status: string;
  current_node: string;
  actions_executed: number;
  experiments_executed: number;
  created_at: string;
}

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "";

export default function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [jobs, setJobs] = useState<AnalysisJob[]>([]);
  const [name, setName] = useState("");
  const [targetUrl, setTargetUrl] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function loadAll() {
    try {
      const [hRes, pRes, jRes] = await Promise.all([
        fetch(`${API_BASE}/health/ready`),
        fetch(`${API_BASE}/api/v1/projects`),
        fetch(`${API_BASE}/api/v1/jobs`),
      ]);
      if (hRes.ok) setHealth(await hRes.json());
      if (pRes.ok) setProjects(await pRes.json());
      if (jRes.ok) setJobs(await jRes.json());
    } catch {
      setError("API unreachable. Start FastAPI backend on port 8000.");
    }
  }

  useEffect(() => {
    void loadAll();
  }, []);

  async function handleCreateProject(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const res = await fetch(`${API_BASE}/api/v1/projects`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, target_url: targetUrl }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(data.message ?? "Failed to create project");
      return;
    }
    setName("");
    setTargetUrl("");
    await loadAll();
  }

  async function handleStartJob(projectId: string) {
    setError(null);
    const res = await fetch(`${API_BASE}/api/v1/jobs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project_id: projectId, auto_start: true }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(data.message ?? "Failed to start job");
      return;
    }
    await loadAll();
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-900/70 px-6 py-4">
        <div className="mx-auto flex max-w-6xl items-center justify-between">
          <div className="flex items-center gap-3">
            <Cpu className="h-6 w-6 text-cyan-400" />
            <div>
              <h1 className="text-lg font-semibold tracking-tight">REVERSE-X</h1>
              <p className="text-xs text-slate-400">
                Autonomous Evidence-Driven Software Reconstruction
              </p>
            </div>
          </div>
          <div className="flex items-center gap-3 text-xs">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-900 px-3 py-1">
              <Activity className="h-3.5 w-3.5 text-emerald-400" />
              API: {health ? `${health.status} (${health.database})` : "connecting..."}
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-900 px-3 py-1">
              <ShieldCheck className="h-3.5 w-3.5 text-cyan-400" />
              Policy Guard Active
            </span>
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-6xl gap-6 p-6 md:grid-cols-3">
        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">
            New Analysis Project
          </h2>
          {error && (
            <div className="mb-3 rounded border border-rose-500/40 bg-rose-950/40 p-2.5 text-xs text-rose-200">
              {error}
            </div>
          )}
          <form onSubmit={handleCreateProject} className="space-y-3">
            <div>
              <label className="mb-1 block text-xs text-slate-400">Project Name</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
                placeholder="CartCore Benchmark"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm focus:border-cyan-400 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-slate-400">Authorized Target URL</label>
              <input
                value={targetUrl}
                onChange={(e) => setTargetUrl(e.target.value)}
                required
                type="url"
                placeholder="http://127.0.0.1:9001"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm focus:border-cyan-400 focus:outline-none"
              />
            </div>
            <button
              type="submit"
              className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-cyan-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-cyan-400"
            >
              <Plus className="h-4 w-4" />
              Register Project
            </button>
          </form>
        </section>

        <section className="space-y-6 md:col-span-2">
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">
              Projects ({projects.length})
            </h2>
            {projects.length === 0 ? (
              <p className="text-sm text-slate-500">No projects registered yet.</p>
            ) : (
              <div className="space-y-2">
                {projects.map((proj) => (
                  <div
                    key={proj.id}
                    className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/70 px-4 py-3"
                  >
                    <div>
                      <div className="font-medium text-slate-100">{proj.name}</div>
                      <div className="font-mono text-xs text-slate-400">{proj.target_url}</div>
                    </div>
                    <button
                      onClick={() => void handleStartJob(proj.id)}
                      className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/10 px-3 py-1.5 text-xs font-medium text-cyan-300 hover:bg-cyan-500/20"
                    >
                      <Play className="h-3.5 w-3.5" />
                      Create Job
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">
              Analysis Jobs ({jobs.length})
            </h2>
            {jobs.length === 0 ? (
              <p className="text-sm text-slate-500">No analysis jobs created yet.</p>
            ) : (
              <div className="space-y-2">
                {jobs.map((job) => (
                  <div
                    key={job.id}
                    className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/70 px-4 py-3 text-sm"
                  >
                    <div>
                      <div className="font-mono text-xs text-slate-300">{job.id}</div>
                      <div className="text-xs text-slate-500">
                        Node: {job.current_node} · Actions: {job.actions_executed} · Experiments:{" "}
                        {job.experiments_executed}
                      </div>
                    </div>
                    <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 font-mono text-xs text-cyan-300">
                      {job.status}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
