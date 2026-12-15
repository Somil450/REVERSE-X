import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  Brain,
  Code2,
  Compass,
  Cpu,
  Download,
  ExternalLink,
  FlaskConical,
  Globe,
  Pause,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Square,
  Trash2,
  XCircle,
} from "lucide-react";
import CodeExplorer from "./components/CodeExplorer";
import DeepExplorationPanel from "./components/DeepExplorationPanel";
import IntelligenceCharts from "./components/IntelligenceCharts";
import LiveStructurePanel from "./components/LiveStructurePanel";
import StateGraphView from "./components/StateGraphView";
import type {
  AnalysisJob,
  HealthStatus,
  JobWorkspace,
  PreviewStatus,
  Project,
  SystemMetrics,
} from "./types";

type WorkspaceTab =
  | "overview"
  | "exploration"
  | "live"
  | "intelligence"
  | "reconstruction"
  | "verification"
  | "export";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "";

export default function App() {
  const [tab, setTab] = useState<WorkspaceTab>("overview");
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [metrics, setMetrics] = useState<SystemMetrics | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [jobs, setJobs] = useState<AnalysisJob[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [workspace, setWorkspace] = useState<JobWorkspace | null>(null);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [fileContent, setFileContent] = useState<string>("");
  const [liveFeed, setLiveFeed] = useState<string[]>([]);
  const [launchingProjectId, setLaunchingProjectId] = useState<string | null>(null);
  const [preview, setPreview] = useState<PreviewStatus | null>(null);
  const [startingPreview, setStartingPreview] = useState(false);
  const selectedFileRef = useRef<string | null>(null);
  selectedFileRef.current = selectedFile;

  // New Project form
  const [name, setName] = useState("");
  const [targetUrl, setTargetUrl] = useState("");
  const [allowLocal, setAllowLocal] = useState(true);
  const [explorationMode, setExplorationMode] = useState<
    "quick_scan" | "deep_scan" | "maximum_coverage"
  >("deep_scan");
  const [crawlStrategy, setCrawlStrategy] = useState<"priority" | "bfs" | "dfs">("priority");
  const [maxPages, setMaxPages] = useState(100);
  const [maxActions, setMaxActions] = useState(300);
  const [maxDepth, setMaxDepth] = useState(6);
  const [maxRequests, setMaxRequests] = useState(2500);
  const [maxDurationSec, setMaxDurationSec] = useState(600);
  const [maxMemoryMb, setMaxMemoryMb] = useState(2048);
  const [workerConcurrency, setWorkerConcurrency] = useState(2);
  const [maxExperimentCost, setMaxExperimentCost] = useState(100);
  const [error, setError] = useState<string | null>(null);

  const loadCore = useCallback(async () => {
    try {
      const [hRes, mRes, pRes, jRes] = await Promise.all([
        fetch(`${API_BASE}/health/ready`),
        fetch(`${API_BASE}/api/v1/system/metrics`),
        fetch(`${API_BASE}/api/v1/projects`),
        fetch(`${API_BASE}/api/v1/jobs`),
      ]);
      if (hRes.ok) setHealth(await hRes.json());
      if (mRes.ok) setMetrics(await mRes.json());
      if (pRes.ok) setProjects(await pRes.json());
      if (jRes.ok) {
        const jobList: AnalysisJob[] = await jRes.json();
        setJobs(jobList);
        if (!selectedJobId && jobList.length > 0) {
          setSelectedJobId(jobList[0].id);
        }
      }
    } catch {
      setError("Backend API unreachable. Start uvicorn on port 8000.");
    }
  }, [selectedJobId]);

  const loadFile = useCallback(async (jobId: string, path: string) => {
    setSelectedFile(path);
    selectedFileRef.current = path;
    const res = await fetch(
      `${API_BASE}/api/v1/jobs/${jobId}/files?path=${encodeURIComponent(path)}`
    );
    if (res.ok) {
      const data = await res.json();
      setFileContent(data.content ?? "");
    }
  }, []);

  const loadWorkspace = useCallback(
    async (jobId: string) => {
      const res = await fetch(`${API_BASE}/api/v1/jobs/${jobId}/workspace`);
      if (res.ok) {
        const data: JobWorkspace = await res.json();
        setWorkspace(data);
        setPreview(data.preview ?? null);
        const curFile = selectedFileRef.current;
        const stillValid = curFile && data.generated_files.includes(curFile);
        if (data.generated_files.length > 0 && !stillValid) {
          void loadFile(jobId, data.generated_files[0]);
        }
      }
    },
    [loadFile]
  );

  useEffect(() => {
    void loadCore();
  }, [loadCore]);

  useEffect(() => {
    const hasActiveJob = jobs.some((j) =>
      ["CREATED", "VALIDATING", "EXPLORING", "LEARNING", "RECONSTRUCTING", "VERIFYING"].includes(
        j.status
      )
    );
    if (!hasActiveJob) return;
    const timer = window.setInterval(() => {
      void loadCore();
      if (selectedJobId) {
        void loadWorkspace(selectedJobId);
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [jobs, selectedJobId, loadCore, loadWorkspace]);

  useEffect(() => {
    if (!selectedJobId) return;
    setSelectedFile(null);
    selectedFileRef.current = null;
    setFileContent("");
    void loadWorkspace(selectedJobId);

    const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsHost = API_BASE ? API_BASE.replace(/^http/, "ws") : `${wsProto}//${window.location.host}`;
    const ws = new WebSocket(`${wsHost}/api/v1/jobs/${selectedJobId}/ws`);
    ws.onmessage = (ev) => {
      setLiveFeed((prev) => [ev.data, ...prev].slice(0, 40));
      void loadCore();
      void loadWorkspace(selectedJobId);
    };
    return () => ws.close();
  }, [selectedJobId, loadCore, loadWorkspace]);

  async function handleCreateProject(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const res = await fetch(`${API_BASE}/api/v1/projects`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        target_url: targetUrl,
        scope_policy: {
          allow_local_benchmark: allowLocal,
          exploration_mode: explorationMode,
          crawl_strategy: crawlStrategy,
          max_pages: maxPages,
          max_actions: maxActions,
          max_depth: maxDepth,
          max_requests: maxRequests,
          max_duration_sec: maxDurationSec,
          max_memory_mb: maxMemoryMb,
          worker_concurrency: workerConcurrency,
          max_experiment_cost: maxExperimentCost,
        },
      }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(data.message ?? "Failed to create project");
      return;
    }
    setName("");
    setTargetUrl("");
    await loadCore();
  }

  async function handleCreateAndRunJob(projectId: string) {
    setError(null);
    setLaunchingProjectId(projectId);
    try {
      const createRes = await fetch(`${API_BASE}/api/v1/jobs`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, auto_start: false }),
      });
      if (!createRes.ok) {
        const data = await createRes.json().catch(() => ({}));
        setError(data.message ?? "Failed to create job");
        return;
      }
      const job: AnalysisJob = await createRes.json();
      setSelectedJobId(job.id);
      const runRes = await fetch(`${API_BASE}/api/v1/jobs/${job.id}/run`, { method: "POST" });
      if (!runRes.ok) {
        const data = await runRes.json().catch(() => ({}));
        setError(data.detail ?? data.message ?? "Failed to start job execution");
      }
      await new Promise((resolve) => window.setTimeout(resolve, 250));
      await loadCore();
      await loadWorkspace(job.id);
    } finally {
      setLaunchingProjectId(null);
    }
  }

  async function handleJobControl(jobId: string, action: "pause" | "resume" | "cancel" | "run") {
    setError(null);
    const res = await fetch(`${API_BASE}/api/v1/jobs/${jobId}/${action}`, { method: "POST" });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(data.message ?? data.detail ?? `Cannot ${action} job from current status`);
      return;
    }
    await loadCore();
    await loadWorkspace(jobId);
  }

  async function handleAuthorizeOrigins(jobId: string, origins: string[], resume: boolean) {
    setError(null);
    const res = await fetch(`${API_BASE}/api/v1/jobs/${jobId}/authorize-origins`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ origins, resume }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(data.message ?? data.detail ?? "Failed to authorize origins");
      return;
    }
    const data = await res.json();
    const nextJobId: string = data.job_id ?? jobId;
    setSelectedJobId(nextJobId);
    await loadCore();
    await loadWorkspace(nextJobId);
  }

  async function handleStartPreview(jobId: string) {
    setError(null);
    setStartingPreview(true);
    try {
      const res = await fetch(`${API_BASE}/api/v1/jobs/${jobId}/preview/start`, {
        method: "POST",
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        setError(data.message ?? data.detail ?? "Failed to launch reconstructed app");
        return;
      }
      const data: PreviewStatus = await res.json();
      setPreview(data);
    } finally {
      setStartingPreview(false);
    }
  }

  async function handleStopPreview(jobId: string) {
    setError(null);
    const res = await fetch(`${API_BASE}/api/v1/jobs/${jobId}/preview/stop`, {
      method: "POST",
    });
    if (res.ok) {
      const data: PreviewStatus = await res.json();
      setPreview(data);
    }
  }

  async function handleDeleteProject(projectId: string) {
    setError(null);
    const res = await fetch(`${API_BASE}/api/v1/projects/${projectId}`, { method: "DELETE" });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(data.message ?? data.detail ?? "Failed to delete project");
      return;
    }
    if (workspace?.job && jobs.find((j) => j.id === workspace.job.id && j.project_id === projectId)) {
      setSelectedJobId(null);
      setWorkspace(null);
      setSelectedFile(null);
      setFileContent("");
    }
    await loadCore();
  }

  const tabs: Array<{ id: WorkspaceTab; label: string; icon: React.ReactNode }> = [
    { id: "overview", label: "Overview", icon: <Cpu className="h-4 w-4" /> },
    { id: "exploration", label: "Deep Exploration", icon: <Compass className="h-4 w-4" /> },
    { id: "live", label: "Live Reverse Eng.", icon: <Globe className="h-4 w-4" /> },
    { id: "intelligence", label: "SCARE Intelligence", icon: <Brain className="h-4 w-4" /> },
    { id: "reconstruction", label: "Reconstruction", icon: <Code2 className="h-4 w-4" /> },
    { id: "verification", label: "Verification", icon: <FlaskConical className="h-4 w-4" /> },
    { id: "export", label: "Export & Evidence", icon: <Download className="h-4 w-4" /> },
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-900/80 px-6 py-3">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <Cpu className="h-6 w-6 text-cyan-400" />
            <div>
              <h1 className="text-base font-semibold tracking-tight">REVERSE-X</h1>
              <p className="text-xs text-slate-400">
                Autonomous Evidence-Driven Software Reverse Engineering Platform
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-950 px-3 py-1">
              <Activity className="h-3.5 w-3.5 text-emerald-400" />
              {health ? `${health.status} (${health.database})` : "connecting..."}
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-950 px-3 py-1">
              <ShieldCheck className="h-3.5 w-3.5 text-cyan-400" />
              Projects: {metrics?.total_projects ?? 0} · Jobs: {metrics?.total_jobs ?? 0}
            </span>
            {selectedJobId && (
              <button
                onClick={() => void loadWorkspace(selectedJobId)}
                className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-900 px-3 py-1 hover:border-cyan-500"
              >
                <RefreshCw className="h-3 w-3" />
                Refresh
              </button>
            )}
          </div>
        </div>

        <nav className="mx-auto mt-3 flex max-w-7xl flex-wrap gap-1">
          {tabs.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                tab === t.id
                  ? "bg-cyan-500 text-slate-950"
                  : "text-slate-300 hover:bg-slate-800"
              }`}
            >
              {t.icon}
              {t.label}
            </button>
          ))}
        </nav>
      </header>

      <main className="mx-auto max-w-7xl p-6">
        {error && (
          <div className="mb-4 rounded-lg border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200">
            {error}
          </div>
        )}

        {tab === "overview" && (
          <div className="grid gap-6 lg:grid-cols-3">
            <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
              <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                New Authorized Analysis Target
              </h2>
              <form onSubmit={handleCreateProject} className="space-y-3 text-xs">
                <div>
                  <label className="mb-1 block text-slate-400">Project Name</label>
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    required
                    placeholder="CartCore Benchmark"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-slate-400">Target URL</label>
                  <input
                    value={targetUrl}
                    onChange={(e) => {
                      const val = e.target.value;
                      setTargetUrl(val);
                      if (/^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(val.trim())) {
                        setAllowLocal(true);
                      }
                    }}
                    required
                    type="url"
                    placeholder="https://app.example.com or http://127.0.0.1:9001"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
                  />
                  <p className="mt-1 text-[11px] text-slate-400">
                    Traces same-domain UI pages, XHR/fetch/GraphQL backend APIs, and inferred DB schemas.
                  </p>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="mb-1 block text-slate-400">Exploration Mode</label>
                    <select
                      value={explorationMode}
                      onChange={(e) => {
                        const mode = e.target.value as
                          | "quick_scan"
                          | "deep_scan"
                          | "maximum_coverage";
                        setExplorationMode(mode);
                        if (mode === "quick_scan") {
                          setMaxPages(15);
                          setMaxActions(30);
                          setMaxDepth(2);
                        } else if (mode === "deep_scan") {
                          setMaxPages(100);
                          setMaxActions(300);
                          setMaxDepth(6);
                        } else {
                          setMaxPages(500);
                          setMaxActions(2000);
                          setMaxDepth(12);
                        }
                      }}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    >
                      <option value="quick_scan">Quick Scan</option>
                      <option value="deep_scan">Deep Scan</option>
                      <option value="maximum_coverage">Maximum Coverage</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-slate-400">Crawl Strategy</label>
                    <select
                      value={crawlStrategy}
                      onChange={(e) =>
                        setCrawlStrategy(e.target.value as "priority" | "bfs" | "dfs")
                      }
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    >
                      <option value="priority">Priority Queue</option>
                      <option value="bfs">Breadth-First (BFS)</option>
                      <option value="dfs">Depth-First (DFS)</option>
                    </select>
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="mb-1 block text-slate-400">Max Pages</label>
                    <input
                      type="number"
                      min={1}
                      max={5000}
                      value={maxPages}
                      onChange={(e) => setMaxPages(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-slate-400">Max Actions</label>
                    <input
                      type="number"
                      min={1}
                      max={20000}
                      value={maxActions}
                      onChange={(e) => setMaxActions(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    />
                  </div>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label className="mb-1 block text-slate-400">Max Depth</label>
                    <input
                      type="number"
                      min={0}
                      max={25}
                      value={maxDepth}
                      onChange={(e) => setMaxDepth(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-slate-400">Max Requests</label>
                    <input
                      type="number"
                      min={1}
                      max={50000}
                      value={maxRequests}
                      onChange={(e) => setMaxRequests(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-slate-400">Timeout (s)</label>
                    <input
                      type="number"
                      min={5}
                      max={7200}
                      value={maxDurationSec}
                      onChange={(e) => setMaxDurationSec(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    />
                  </div>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label className="mb-1 block text-slate-400">Memory (MB)</label>
                    <input
                      type="number"
                      min={128}
                      max={16384}
                      value={maxMemoryMb}
                      onChange={(e) => setMaxMemoryMb(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-slate-400">Workers</label>
                    <input
                      type="number"
                      min={1}
                      max={16}
                      value={workerConcurrency}
                      onChange={(e) => setWorkerConcurrency(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-slate-400">Max Exp Cost</label>
                    <input
                      type="number"
                      min={1}
                      max={10000}
                      value={maxExperimentCost}
                      onChange={(e) => setMaxExperimentCost(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5"
                    />
                  </div>
                </div>
                <label className="flex items-center gap-2 text-slate-300">
                  <input
                    type="checkbox"
                    checked={allowLocal}
                    onChange={(e) => setAllowLocal(e.target.checked)}
                  />
                  Allow controlled local benchmark loopback
                </label>
                <button
                  type="submit"
                  className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-cyan-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-cyan-400"
                >
                  <Plus className="h-4 w-4" />
                  Register Project
                </button>
              </form>
            </section>

            <section className="space-y-6 lg:col-span-2">
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Registered Targets ({projects.length})
                </h2>
                <div className="space-y-2">
                  {projects.map((p) => (
                    <div
                      key={p.id}
                      className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/70 px-4 py-3"
                    >
                      <div>
                        <div className="text-sm font-medium">{p.name}</div>
                        <div className="font-mono text-xs text-slate-400">{p.target_url}</div>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          onClick={() => void handleCreateAndRunJob(p.id)}
                          disabled={launchingProjectId === p.id}
                          className="inline-flex items-center gap-1.5 rounded-md bg-cyan-500/15 px-3 py-1.5 text-xs font-medium text-cyan-300 hover:bg-cyan-500/25 disabled:opacity-50"
                        >
                          <Play className="h-3.5 w-3.5" />
                          {launchingProjectId === p.id ? "Starting..." : "Run Analysis"}
                        </button>
                        <button
                          onClick={() => void handleDeleteProject(p.id)}
                          title="Delete project and its jobs"
                          className="rounded-md border border-slate-800 p-1.5 text-slate-400 hover:border-rose-500/40 hover:bg-rose-950/30 hover:text-rose-300"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                  {projects.length === 0 && (
                    <p className="text-sm text-slate-500">No targets registered yet.</p>
                  )}
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Analysis Jobs ({jobs.length})
                </h2>
                <div className="space-y-2">
                  {jobs.map((j) => (
                    <div
                      key={j.id}
                      onClick={() => setSelectedJobId(j.id)}
                      className={`flex cursor-pointer items-center justify-between rounded-lg border px-4 py-3 text-xs transition ${
                        selectedJobId === j.id
                          ? "border-cyan-500/60 bg-cyan-950/20"
                          : "border-slate-800 bg-slate-950/70"
                      }`}
                    >
                      <div>
                        <div className="font-mono text-slate-200">{j.id}</div>
                        <div className="text-slate-400">Node: {j.current_node}</div>
                        {j.error_message && (
                          <div className="text-rose-400">{j.error_message}</div>
                        )}
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="rounded-full border border-slate-700 px-2.5 py-0.5 font-mono text-cyan-300">
                          {j.status}
                        </span>
                        {(j.status === "CREATED" || j.status === "PAUSED") && (
                          <button
                            onClick={(ev) => {
                              ev.stopPropagation();
                              void handleJobControl(
                                j.id,
                                j.status === "PAUSED" ? "resume" : "run"
                              );
                            }}
                            title={j.status === "PAUSED" ? "Resume" : "Run"}
                            className="rounded p-1 text-emerald-400 hover:bg-slate-800"
                          >
                            <Play className="h-3.5 w-3.5" />
                          </button>
                        )}
                        {["VALIDATING", "EXPLORING", "LEARNING", "RECONSTRUCTING", "VERIFYING"].includes(
                          j.status
                        ) && (
                          <button
                            onClick={(ev) => {
                              ev.stopPropagation();
                              void handleJobControl(j.id, "pause");
                            }}
                            title="Pause"
                            className="rounded p-1 text-slate-400 hover:bg-slate-800"
                          >
                            <Pause className="h-3.5 w-3.5" />
                          </button>
                        )}
                        {![
                          "COMPLETED",
                          "FAILED",
                          "CANCELLED",
                        ].includes(j.status) && (
                          <button
                            onClick={(ev) => {
                              ev.stopPropagation();
                              void handleJobControl(j.id, "cancel");
                            }}
                            title="Cancel active job"
                            className="rounded p-1 text-rose-400 hover:bg-slate-800"
                          >
                            <XCircle className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </section>
          </div>
        )}

        {tab === "exploration" && (
          <DeepExplorationPanel
            workspace={workspace}
            onJobControl={handleJobControl}
            onAuthorizeOrigins={handleAuthorizeOrigins}
          />
        )}

        {tab === "live" && (
          <div className="space-y-6">
            <div className="grid gap-4 md:grid-cols-3">
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="text-xs text-slate-400">Pages Discovered</div>
                <div className="mt-1 text-2xl font-semibold">
                  {workspace?.discovery?.pages_visited ?? 0}
                </div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="text-xs text-slate-400">Actions Executed</div>
                <div className="mt-1 text-2xl font-semibold">{workspace?.actions.length ?? 0}</div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="text-xs text-slate-400">Observed Endpoints</div>
                <div className="mt-1 text-2xl font-semibold">
                  {workspace?.network_report?.endpoints.length ?? 0}
                </div>
              </div>
            </div>

            <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
              <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                Application State & Transition Graph (React Flow)
              </h2>
              <StateGraphView ir={workspace?.behavioral_ir ?? null} />
            </section>

            <LiveStructurePanel
              workspace={workspace}
              onInspectFile={(path) => {
                if (selectedJobId) {
                  void loadFile(selectedJobId, path);
                }
                setTab("reconstruction");
              }}
            />

            <div className="grid gap-6 lg:grid-cols-2">
              <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                  API Endpoint Explorer
                </h3>
                <div className="space-y-2 text-xs">
                  {(workspace?.network_report?.endpoints ?? []).map((ep) => (
                    <div
                      key={ep.endpoint_id}
                      className="rounded border border-slate-800 bg-slate-950 p-2.5"
                    >
                      <div className="flex items-center justify-between font-mono">
                        <span className="text-cyan-300">
                          {ep.method} {ep.path_template}
                        </span>
                        <span className="text-slate-400">{ep.epistemic_status}</span>
                      </div>
                      <div className="mt-1 text-slate-400">
                        Observed: {ep.observed_count} · Statuses: {ep.status_codes.join(", ")}
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Live WebSocket Stream & Action Timeline
                </h3>
                <div className="max-h-64 space-y-1.5 overflow-y-auto font-mono text-xs">
                  {liveFeed.map((msg, idx) => (
                    <div key={idx} className="rounded bg-slate-950 px-2 py-1 text-emerald-300">
                      {msg}
                    </div>
                  ))}
                  {(workspace?.actions ?? []).map((a) => (
                    <div key={a.action_id} className="rounded bg-slate-950 px-2 py-1 text-slate-300">
                      [{a.execution_outcome}] {a.action_type} → {a.element_identifier}
                    </div>
                  ))}
                </div>
              </section>
            </div>
          </div>
        )}

        {tab === "intelligence" && (
          <div className="space-y-6">
            <IntelligenceCharts results={workspace?.scare_results ?? []} />

            <div className="grid gap-6 lg:grid-cols-2">
              <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Learned Business Rules ({workspace?.behavioral_ir?.rules.length ?? 0})
                </h3>
                <div className="space-y-2 text-xs">
                  {(workspace?.behavioral_ir?.rules ?? []).map((r) => (
                    <div key={r.rule_id} className="rounded border border-slate-800 bg-slate-950 p-3">
                      <div className="flex justify-between font-medium text-cyan-300">
                        <span>{r.name}</span>
                        <span className="font-mono text-slate-400">{r.epistemic_status}</span>
                      </div>
                      <p className="mt-1 text-slate-400">{r.description}</p>
                      <div className="mt-1 font-mono text-[11px] text-slate-500">
                        Evidence refs: {r.evidence_refs.length}
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Unresolved Behavior & Evidence ({workspace?.evidence.length ?? 0})
                </h3>
                <div className="space-y-2 text-xs">
                  {(workspace?.behavioral_ir?.unknowns ?? []).map((u) => (
                    <div
                      key={u.unknown_id}
                      className="rounded border border-amber-500/30 bg-amber-950/20 p-3"
                    >
                      <div className="font-medium text-amber-300">
                        {u.area} ({u.reason})
                      </div>
                      <p className="mt-1 text-slate-300">{u.description}</p>
                    </div>
                  ))}
                  {(workspace?.evidence ?? []).slice(0, 12).map((ev) => (
                    <div
                      key={ev.evidence_id}
                      className="flex justify-between rounded border border-slate-800 bg-slate-950 px-3 py-2 font-mono"
                    >
                      <span>{ev.kind}</span>
                      <span className="text-slate-400">{ev.source_ref}</span>
                    </div>
                  ))}
                </div>
              </section>
            </div>
          </div>
        )}

        {tab === "reconstruction" && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs">
              <div className="flex flex-wrap items-center gap-4">
                <span>
                  Static AST Safety Scan:{" "}
                  <strong
                    className={
                      workspace?.reconstruction?.static_scan_passed
                        ? "text-emerald-400"
                        : "text-amber-400"
                    }
                  >
                    {workspace?.reconstruction
                      ? workspace.reconstruction.static_scan_passed
                        ? "PASSED"
                        : "FAILED"
                      : "Not run"}
                  </strong>
                </span>
                <span className="font-mono text-slate-400">
                  Entities: {workspace?.behavioral_ir?.entities.length ?? 0}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {selectedJobId &&
                  workspace?.reconstruction?.project_dir &&
                  (preview?.status === "running" || preview?.status === "backend_only" ? (
                    <button
                      onClick={() => void handleStopPreview(selectedJobId)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/50 bg-rose-950/40 px-3 py-1.5 font-medium text-rose-200 hover:bg-rose-950/70"
                    >
                      <Square className="h-3.5 w-3.5" />
                      Stop Live App
                    </button>
                  ) : (
                    <button
                      disabled={startingPreview}
                      onClick={() => void handleStartPreview(selectedJobId)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3.5 py-1.5 font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                    >
                      <Play className="h-3.5 w-3.5" />
                      {startingPreview
                        ? "Building & Starting App..."
                        : "Run Reconstructed App"}
                    </button>
                  ))}

                {selectedJobId && workspace?.reconstruction?.archive_path && (
                  <a
                    href={`${API_BASE}/api/v1/jobs/${selectedJobId}/export`}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-500 px-3.5 py-1.5 font-semibold text-slate-950 hover:bg-cyan-400"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Download .ZIP
                  </a>
                )}
              </div>
            </div>

            {preview && preview.status !== "stopped" && (
              <section className="space-y-4 rounded-xl border border-emerald-500/40 bg-slate-900/80 p-5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-semibold text-emerald-300">
                      Live Reconstructed Full-Stack Runtime ({preview.status.toUpperCase()})
                    </h3>
                    <p className="mt-0.5 text-slate-400">
                      Running independently on isolated localhost ports with seeded SQLite data
                      — click any created file pill below to inspect how it works.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {preview.frontend_url && (
                      <a
                        href={preview.frontend_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-950/30 px-2.5 py-1 text-emerald-200 hover:bg-emerald-950/60"
                      >
                        Open UI ({preview.frontend_url})
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                    {preview.docs_url && (
                      <a
                        href={preview.docs_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 rounded border border-cyan-500/40 bg-cyan-950/30 px-2.5 py-1 text-cyan-200 hover:bg-cyan-950/60"
                      >
                        Open Backend Swagger (/docs)
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </div>
                </div>

                {preview.error && (
                  <div className="rounded border border-amber-500/40 bg-amber-950/30 p-2.5 text-amber-200">
                    {preview.error}
                  </div>
                )}

                {preview.architecture_map.length > 0 && (
                  <div className="grid gap-3 md:grid-cols-3">
                    {preview.architecture_map.map((item) => (
                      <div
                        key={item.layer}
                        className="rounded-lg border border-slate-800 bg-slate-950/80 p-3"
                      >
                        <div className="font-semibold text-cyan-300">{item.layer}</div>
                        <p className="mt-1 text-[11px] text-slate-400">{item.description}</p>
                        <div className="mt-2 flex flex-wrap gap-1">
                          {item.files.map((fp) => (
                            <button
                              key={fp}
                              onClick={() => {
                                if (selectedJobId) void loadFile(selectedJobId, fp);
                              }}
                              className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-200 hover:border-cyan-400"
                            >
                              {fp}
                            </button>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {preview.frontend_url && (
                  <div className="overflow-hidden rounded-lg border border-slate-800 bg-slate-950">
                    <iframe
                      title="Live Reconstructed UI Preview"
                      src={preview.frontend_url}
                      className="h-[520px] w-full border-0"
                    />
                  </div>
                )}
              </section>
            )}

            <CodeExplorer
              files={workspace?.generated_files ?? []}
              selectedPath={selectedFile}
              fileContent={fileContent}
              onSelectFile={(path) => {
                if (selectedJobId) void loadFile(selectedJobId, path);
              }}
            />
          </div>
        )}

        {tab === "verification" && (
          <div className="space-y-6">
            {!workspace?.repair_summary ? (
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-sm text-slate-500">
                No differential verification run recorded for this job yet.
              </div>
            ) : (
              <>
                <div className="grid gap-4 md:grid-cols-3">
                  <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">Initial Match Rate</div>
                    <div className="mt-1 text-2xl font-semibold">
                      {(workspace.repair_summary.initial_report.match_rate * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">Final Match Rate</div>
                    <div className="mt-1 text-2xl font-semibold text-emerald-400">
                      {(workspace.repair_summary.final_report.match_rate * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                    <div className="text-xs text-slate-400">Repair Iterations</div>
                    <div className="mt-1 text-2xl font-semibold">
                      {workspace.repair_summary.attempts.length} (
                      {workspace.repair_summary.stopped_reason})
                    </div>
                  </div>
                </div>

                <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                  <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
                    Remaining Counterexamples (
                    {workspace.repair_summary.final_report.counterexamples.length})
                  </h3>
                  <div className="space-y-2 text-xs">
                    {workspace.repair_summary.final_report.counterexamples.map((cx) => (
                      <div
                        key={cx.counterexample_id}
                        className="rounded border border-rose-500/30 bg-rose-950/20 p-3 font-mono"
                      >
                        {cx.method} {cx.path} — {cx.mismatch_reason}
                      </div>
                    ))}
                  </div>
                </section>
              </>
            )}
          </div>
        )}

        {tab === "export" && (
          <div className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/60 p-6">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <h2 className="text-base font-semibold">Export Complete Reconstructed Bundle</h2>
                <p className="text-xs text-slate-400">
                  Includes standalone FastAPI backend, SQLAlchemy/SQLite persistence, React/TS
                  frontend, Docker Compose, Behavioral IR, OpenAPI spec, and Evidence Report.
                </p>
              </div>
              {selectedJobId && workspace?.reconstruction?.archive_path && (
                <a
                  href={`${API_BASE}/api/v1/jobs/${selectedJobId}/export`}
                  className="inline-flex items-center gap-2 rounded-lg bg-cyan-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-cyan-400"
                >
                  <Download className="h-4 w-4" />
                  Download .ZIP Archive
                </a>
              )}
            </div>
            <pre className="max-h-96 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-4 text-xs text-slate-300">
              {JSON.stringify(workspace?.behavioral_ir ?? { status: "no_ir_yet" }, null, 2)}
            </pre>
          </div>
        )}
      </main>
    </div>
  );
}
