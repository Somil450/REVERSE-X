import Editor from "@monaco-editor/react";
import { FileCode2 } from "lucide-react";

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

export default function CodeExplorer({
  files,
  selectedPath,
  fileContent,
  onSelectFile,
}: Props) {
  if (files.length === 0) {
    return (
      <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-6 text-sm text-slate-500">
        No generated source artifacts yet.
      </div>
    );
  }

  return (
    <div className="grid gap-4 md:grid-cols-4">
      <div className="max-h-[480px] overflow-y-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
        <div className="mb-2 px-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
          Generated Files ({files.length})
        </div>
        <div className="space-y-1">
          {files.map((f) => (
            <button
              key={f}
              onClick={() => onSelectFile(f)}
              className={`flex w-full items-center gap-2 rounded px-2 py-1.5 text-left font-mono text-xs transition ${
                selectedPath === f
                  ? "bg-cyan-500/20 text-cyan-300"
                  : "text-slate-300 hover:bg-slate-800/70"
              }`}
            >
              <FileCode2 className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              <span className="truncate">{f}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="overflow-hidden rounded-lg border border-slate-800 bg-slate-950 md:col-span-3">
        <div className="border-b border-slate-800 px-3 py-2 font-mono text-xs text-slate-400">
          {selectedPath ?? "Select a file to inspect"}
        </div>
        <Editor
          height="440px"
          theme="vs-dark"
          language={detectLanguage(selectedPath)}
          value={fileContent}
          options={{ readOnly: true, minimap: { enabled: false }, fontSize: 12 }}
        />
      </div>
    </div>
  );
}
