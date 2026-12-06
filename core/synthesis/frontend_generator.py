"""Independent React + TypeScript frontend synthesizer wired to the reconstructed backend."""

import json
from pathlib import Path
from typing import Any

from core.domain.behavior import BehavioralIR
from core.domain.discovery import ControlKind, DiscoveryResult
from core.domain.network import NetworkIntelligenceReport
from core.synthesis.db_generator import _safe_identifier


class ReactFrontendGenerator:
    """Synthesizes an independently authored React + TypeScript + Vite frontend."""

    @property
    def target_framework(self) -> str:
        return "react-typescript"

    def generate(
        self,
        *,
        output_dir: Path,
        ir: BehavioralIR,
        discovery: DiscoveryResult,
        network_report: NetworkIntelligenceReport,
    ) -> dict[str, object]:
        output_dir.mkdir(parents=True, exist_ok=True)
        src_dir = output_dir / "src"
        api_dir = src_dir / "api"
        components_dir = src_dir / "components"
        api_dir.mkdir(parents=True, exist_ok=True)
        components_dir.mkdir(parents=True, exist_ok=True)

        # Extract representative computed style tokens from discovered pages
        primary_bg = "#0f172a"
        primary_fg = "#f8fafc"
        font_family = "system-ui, -apple-system, sans-serif"
        for page in discovery.pages:
            for ctrl in page.controls:
                if ctrl.computed_style.get("fontFamily"):
                    font_family = ctrl.computed_style["fontFamily"]
                    break
            break

        package_json = {
            "name": f"reconstructed-{_safe_identifier(ir.project_id).lower()}",
            "private": True,
            "version": "0.1.0",
            "type": "module",
            "scripts": {
                "dev": "vite",
                "build": "tsc -b && vite build",
                "preview": "vite preview",
            },
            "dependencies": {
                "react": "^18.3.1",
                "react-dom": "^18.3.1",
            },
            "devDependencies": {
                "@types/react": "^18.3.0",
                "@types/react-dom": "^18.3.0",
                "@vitejs/plugin-react": "^4.3.4",
                "typescript": "^5.6.3",
                "vite": "^6.0.1",
            },
        }

        tsconfig_json = {
            "compilerOptions": {
                "target": "ES2022",
                "lib": ["ES2022", "DOM", "DOM.Iterable"],
                "module": "ESNext",
                "skipLibCheck": True,
                "moduleResolution": "Bundler",
                "noEmit": True,
                "jsx": "react-jsx",
                "strict": True,
            },
            "include": ["src"],
        }

        vite_config = """import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { port: 5174 },
});
"""

        index_html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>Reconstructed App — {ir.project_id}</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
"""

        theme_css = f""":root {{
  --bg-surface: {primary_bg};
  --fg-primary: {primary_fg};
  --font-base: {font_family};
}}
body {{
  margin: 0;
  font-family: var(--font-base);
  background: var(--bg-surface);
  color: var(--fg-primary);
}}
.rx-container {{ max-width: 960px; margin: 0 auto; padding: 2rem; }}
.rx-card {{ border: 1px solid #334155; border-radius: 10px; padding: 1.25rem; margin-bottom: 1rem; background: #1e293b; }}
.rx-btn {{ background: #06b6d4; color: #0f172a; border: none; padding: 0.5rem 1rem; border-radius: 6px; font-weight: 600; cursor: pointer; }}
.rx-input {{ background: #0f172a; color: #f8fafc; border: 1px solid #475569; border-radius: 6px; padding: 0.45rem 0.75rem; width: 100%; box-sizing: border-box; }}
.rx-error {{ color: #fda4af; font-size: 0.875rem; margin-top: 0.5rem; }}
"""

        # Build typed API client pointing STRICTLY to reconstructed backend (VITE_BACKEND_URL or localhost:8001)
        client_lines = [
            "/* Independent API client wired exclusively to the reconstructed backend. */",
            "",
            "const BASE_URL = import.meta.env.VITE_BACKEND_URL ?? 'http://127.0.0.1:8001';",
            "",
            "export async function apiRequest<T = unknown>(",
            "  method: string,",
            "  path: string,",
            "  body?: Record<string, unknown>",
            "): Promise<T> {",
            "  const res = await fetch(`${BASE_URL}${path}`, {",
            "    method,",
            "    headers: { 'Content-Type': 'application/json' },",
            "    body: body && method !== 'GET' ? JSON.stringify(body) : undefined,",
            "  });",
            "  const data = await res.json().catch(() => ({}));",
            "  if (!res.ok) {",
            "    throw new Error((data as { detail?: string }).detail ?? `HTTP ${res.status}`);",
            "  }",
            "  return data as T;",
            "}",
            "",
        ]

        endpoint_specs: list[dict[str, Any]] = []
        for idx, ep in enumerate(network_report.endpoints):
            fn_name = f"callEndpoint{idx}"
            props = list(ep.request_schema.get("properties", {}).keys())
            endpoint_specs.append(
                {
                    "id": idx,
                    "fnName": fn_name,
                    "method": ep.method,
                    "path": ep.path_template,
                    "fields": props,
                }
            )
            if ep.method == "GET":
                client_lines.append(
                    f"export const {fn_name} = () => apiRequest('GET', '{ep.path_template.replace('{id}', '1')}');"
                )
            else:
                client_lines.append(
                    f"export const {fn_name} = (payload: Record<string, unknown>) => "
                    f"apiRequest('{ep.method}', '{ep.path_template.replace('{id}', '1')}', payload);"
                )

        # Map correlated selectors/labels to endpoint indices
        corr_by_sel: dict[str, int] = {}
        ep_index_by_sig = {f"{ep['method']} {ep['path']}": ep["id"] for ep in endpoint_specs}
        for corr in network_report.correlations:
            if corr.endpoint_signatures:
                sig = corr.endpoint_signatures[0]
                if sig in ep_index_by_sig:
                    corr_by_sel[corr.element_identifier] = int(ep_index_by_sig[sig])

        # Build interactive App.tsx from discovered pages/controls & correlated endpoints
        routes_meta = [
            {
                "route": p.route_path,
                "title": p.title or p.route_path,
                "controls": [
                    {
                        "id": c.control_id,
                        "kind": c.kind.value,
                        "label": c.name or c.text or c.control_id,
                        "targetEndpointId": corr_by_sel.get(c.selector),
                        "options": c.options,
                        "min": c.min_value,
                        "max": c.max_value,
                    }
                    for c in p.controls
                    if c.visible and c.kind != ControlKind.LINK
                ][:20],
            }
            for p in discovery.pages
        ] or [{"route": "/", "title": "Home", "controls": []}]

        app_tsx = f"""import {{ useState }} from "react";
import {{ apiRequest }} from "./api/client";

interface EndpointSpec {{
  id: number;
  method: string;
  path: string;
  fields: string[];
}}

interface RouteSpec {{
  route: string;
  title: string;
  controls: Array<{{
    id: string;
    kind: string;
    label: string;
    targetEndpointId?: number | null;
    options: string[];
    min: number | null;
    max: number | null;
  }}>;
}}

const ROUTES: RouteSpec[] = {json.dumps(routes_meta, indent=2)};
const ENDPOINTS: EndpointSpec[] = {json.dumps(endpoint_specs, indent=2)};

export default function App() {{
  const [activeRoute, setActiveRoute] = useState<string>(ROUTES[0]?.route ?? "/");
  const [formState, setFormState] = useState<Record<string, unknown>>({{}});
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<unknown>(null);

  const currentView = ROUTES.find((r) => r.route === activeRoute) ?? ROUTES[0];

  async function invokeEndpoint(ep: EndpointSpec) {{
    setLoading(true);
    setError(null);
    try {{
      const path = ep.path.replace("{{id}}", "1");
      const data = await apiRequest(ep.method, path, formState);
      setResult(data);
    }} catch (err) {{
      setError(err instanceof Error ? err.message : "Request failed");
    }} finally {{
      setLoading(false);
    }}
  }}

  return (
    <div className="rx-container">
      <header style={{{{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "1.5rem" }}}}>
        <h1>Reconstructed Application</h1>
        <nav style={{{{ display: "flex", gap: "0.5rem" }}}}>
          {{ROUTES.map((r) => (
            <button
              key={{r.route}}
              className="rx-btn"
              style={{{{ opacity: r.route === activeRoute ? 1 : 0.6 }}}}
              onClick={{() => setActiveRoute(r.route)}}
            >
              {{r.title}}
            </button>
          ))}}
        </nav>
      </header>

      <section className="rx-card">
        <h2>{{currentView?.title}}</h2>
        <div style={{{{ display: "grid", gap: "0.75rem" }}}}>
          {{currentView?.controls.map((ctrl) => (
            <div key={{ctrl.id}}>
              <label style={{{{ display: "block", marginBottom: "0.25rem", fontSize: "0.875rem" }}}}>
                {{ctrl.label}}
              </label>
              {{ctrl.kind === "switch" || ctrl.kind === "checkbox" ? (
                <input
                  type="checkbox"
                  checked={{Boolean(formState[ctrl.label])}}
                  onChange={{(e) => setFormState({{ ...formState, [ctrl.label]: e.target.checked }})}}
                />
              ) : ctrl.kind === "slider" ? (
                <input
                  type="range"
                  min={{ctrl.min ?? 0}}
                  max={{ctrl.max ?? 100}}
                  value={{Number(formState[ctrl.label] ?? ctrl.min ?? 0)}}
                  onChange={{(e) => setFormState({{ ...formState, [ctrl.label]: Number(e.target.value) }})}}
                />
              ) : ctrl.kind === "dropdown" ? (
                <select
                  className="rx-input"
                  value={{String(formState[ctrl.label] ?? ctrl.options[0] ?? "")}}
                  onChange={{(e) => setFormState({{ ...formState, [ctrl.label]: e.target.value }})}}
                >
                  {{ctrl.options.map((opt) => (
                    <option key={{opt}} value={{opt}}>{{opt}}</option>
                  ))}}
                </select>
              ) : ctrl.kind === "button" ? (
                <button
                  className="rx-btn"
                  disabled={{loading}}
                  onClick={{() => {{
                    const ep =
                      ENDPOINTS.find((item) => item.id === ctrl.targetEndpointId) ??
                      ENDPOINTS[0];
                    if (ep) void invokeEndpoint(ep);
                  }}}}
                >
                  {{ctrl.label}}
                </button>
              ) : (
                <input
                  className="rx-input"
                  value={{String(formState[ctrl.label] ?? "")}}
                  onChange={{(e) => setFormState({{ ...formState, [ctrl.label]: e.target.value }})}}
                />
              )}}
            </div>
          ))}}
        </div>
      </section>

      <section className="rx-card">
        <h3>Backend Operations</h3>
        <div style={{{{ display: "flex", flexWrap: "wrap", gap: "0.5rem" }}}}>
          {{ENDPOINTS.map((ep) => (
            <button key={{ep.id}} className="rx-btn" disabled={{loading}} onClick={{() => void invokeEndpoint(ep)}}>
              {{ep.method}} {{ep.path}}
            </button>
          ))}}
        </div>
        {{loading && <p>Executing request against reconstructed backend...</p>}}
        {{error && <div className="rx-error">Error: {{error}}</div>}}
        {{result !== null && (
          <pre style={{{{ marginTop: "1rem", overflowX: "auto" }}}}>
            {{JSON.stringify(result, null, 2)}}
          </pre>
        )}}
      </section>
    </div>
  );
}}
"""

        main_tsx = """import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/theme.css";
import App from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
"""

        (output_dir / "package.json").write_text(
            json.dumps(package_json, indent=2), encoding="utf-8"
        )
        (output_dir / "tsconfig.json").write_text(
            json.dumps(tsconfig_json, indent=2), encoding="utf-8"
        )
        (output_dir / "vite.config.ts").write_text(vite_config, encoding="utf-8")
        (output_dir / "index.html").write_text(index_html, encoding="utf-8")
        styles_dir = src_dir / "styles"
        styles_dir.mkdir(parents=True, exist_ok=True)
        (styles_dir / "theme.css").write_text(theme_css, encoding="utf-8")
        (api_dir / "client.ts").write_text("\n".join(client_lines) + "\n", encoding="utf-8")
        (src_dir / "App.tsx").write_text(app_tsx, encoding="utf-8")
        (src_dir / "main.tsx").write_text(main_tsx, encoding="utf-8")

        return {
            "framework": self.target_framework,
            "routes_generated": len(routes_meta),
            "endpoints_wired": len(endpoint_specs),
            "files": [
                "package.json",
                "tsconfig.json",
                "vite.config.ts",
                "index.html",
                "src/styles/theme.css",
                "src/api/client.ts",
                "src/App.tsx",
                "src/main.tsx",
            ],
        }
