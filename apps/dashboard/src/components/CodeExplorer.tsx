import { useMemo, useState } from "react";
import Editor from "@monaco-editor/react";
import { FileCode2, FolderOpen } from "lucide-react";

interface Props {
  files: string[];
  selectedPath: string | null;
  fileContent: string;
  onSelectFile: (path: string) => void;
}

function detectLanguage(path: string | null): string {
  if (!path) return "plaintext";
  if (path.endsWith(".py")) return "python";
  if (path.endsWith(".ts") || path.endsWith(".tsx")) return "typescript";
  if (path.endsWith(".json")) return "json";
  if (path.endsWith(".sql")) return "sql";
  if (path.endsWith(".css")) return "css";
  if (path.endsWith(".html")) return "html";
  if (path.endsWith(".yml") || path.endsWith(".yaml")) return "yaml";
  if (path.endsWith(".md")) return "markdown";
  return "plaintext";
}

function groupFiles(files: string[]): Array<{ group: string; items: string[] }> {
  const buckets = new Map<string, string[]>();
  for (const f of files) {
    const group = f.startsWith("backend/")
      ? "backend/"
      : f.startsWith("frontend/")
        ? "frontend/"
        : f.startsWith("tests/")
          ? "tests/"
          : "root / docs";
    const list = buckets.get(group) ?? [];
    list.push(f);
    buckets.set(group, list);
  }
  const order = ["backend/", "frontend/", "tests/", "root / docs"];
  return order.filter((g) => buckets.has(g)).map((g) => ({ group: g, items: buckets.get(g) ?? [] }));
}

export default function CodeExplorer({
  files,
  selectedPath,
  fileContent,
  onSelectFile,
}: Props) {
  const [filter, setFilter] = useState("");

  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return q ? files.filter((f) => f.toLowerCase().includes(q)) : files;
  }, [files, filter]);

  const grouped = useMemo(() => groupFiles(filtered), [filtered]);

  if (files.length === 0) {
    return (
      <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-6 text-sm text-slate-500">
        No generated source artifacts yet.
      </div>
    );
  }

  return (
    <div className="grid gap-4 md:grid-cols-4">
      <div className="flex max-h-[720px] flex-col rounded-lg border border-slate-800 bg-slate-950 p-2">
        <div className="mb-2 flex items-center justify-between px-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
          <span>
            Generated Files ({filtered.length}/{files.length})
          </span>
        </div>
        <input
          type="text"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Filter files (e.g. routes, App)..."
          className="mb-2 w-full rounded border border-slate-800 bg-slate-900 px-2 py-1 text-xs text-slate-200 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
        />
        <div className="flex-1 space-y-3 overflow-y-auto pr-1">
          {grouped.map(({ group, items }) => (
            <div key={group}>
              <div className="mb-1 flex items-center gap-1.5 px-2 text-[10px] font-semibold uppercase tracking-wider text-cyan-400/80">
                <FolderOpen className="h-3 w-3" />
                {group} ({items.length})
              </div>
              <div className="space-y-0.5">
                {items.map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => onSelectFile(f)}
                    title={f}
                    className={`flex w-full items-center gap-2 rounded px-2 py-1 text-left font-mono text-xs transition ${
                      selectedPath === f
                        ? "bg-cyan-500/20 text-cyan-300"
                        : "text-slate-300 hover:bg-slate-800/70"
                    }`}
                  >
                    <FileCode2 className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                    <span className="truncate">
                      {group !== "root / docs" && f.startsWith(group) ? f.slice(group.length) : f}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="overflow-hidden rounded-lg border border-slate-800 bg-slate-950 md:col-span-3">
        <div className="border-b border-slate-800 px-3 py-2 font-mono text-xs text-slate-300">
          {selectedPath ?? "Select a file to inspect"}
        </div>
        <Editor
          height="660px"
          theme="vs-dark"
          language={detectLanguage(selectedPath)}
          value={fileContent}
          options={{ readOnly: true, minimap: { enabled: false }, fontSize: 12 }}
        />
      </div>
    </div>
  );
}
