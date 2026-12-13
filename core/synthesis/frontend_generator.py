"""Independent React + TypeScript frontend synthesizer wired to the reconstructed backend."""

import json
from pathlib import Path
from typing import Any

from core.domain.behavior import BehavioralIR
from core.domain.discovery import ControlKind, DiscoveryResult
from core.domain.network import NetworkIntelligenceReport
from core.synthesis.db_generator import _safe_identifier, _table_name


def _valid_css_color(val: str | None, fallback: str) -> str:
    if not val:
        return fallback
    cleaned = val.strip()
    if cleaned in {"transparent", "rgba(0, 0, 0, 0)", "inherit", "initial"}:
        return fallback
    return cleaned


class ReactFrontendGenerator:
    """Synthesizes an independently authored multi-page React + TypeScript + Vite frontend."""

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
        data_dir = src_dir / "data"
        components_dir = src_dir / "components"
        styles_dir = src_dir / "styles"
        for d in (api_dir, data_dir, components_dir, styles_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Extract representative design tokens from discovered pages
        primary_bg = "#0f172a"
        primary_fg = "#f8fafc"
        header_bg = "#1e293b"
        accent_color = "#06b6d4"
        font_family = "system-ui, -apple-system, sans-serif"
        meta_desc = ""
        for page in discovery.pages:
            t = page.theme_tokens or {}
            primary_bg = _valid_css_color(t.get("backgroundColor"), primary_bg)
            primary_fg = _valid_css_color(t.get("textColor"), primary_fg)
            header_bg = _valid_css_color(t.get("headerBg"), header_bg)
            accent_color = _valid_css_color(t.get("accentColor"), accent_color)
            if t.get("fontFamily"):
                font_family = t["fontFamily"]
            if t.get("metaDescription") and not meta_desc:
                meta_desc = t["metaDescription"]
            if t:
                break
        if font_family == "system-ui, -apple-system, sans-serif":
            for page in discovery.pages:
                for ctrl in page.controls:
                    if ctrl.computed_style.get("fontFamily"):
                        font_family = ctrl.computed_style["fontFamily"]
                        break
                break

        site_title = (
            next((p.title for p in discovery.pages if p.title), "")
            or f"Reconstructed App — {ir.project_id}"
        )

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
    <title>{site_title}</title>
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
  --bg-header: {header_bg};
  --accent-primary: {accent_color};
  --font-base: {font_family};
}}
body {{
  margin: 0;
  font-family: var(--font-base);
  background: var(--bg-surface);
  color: var(--fg-primary);
}}
.rx-header {{
  border-bottom: 1px solid rgba(148, 163, 184, 0.25);
  background: var(--bg-header);
  padding: 0.9rem 1.5rem;
}}
.rx-container {{ max-width: 1120px; margin: 0 auto; padding: 1.5rem; }}
.rx-card {{
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 10px;
  padding: 1.25rem;
  margin-bottom: 1rem;
  background: rgba(15, 23, 42, 0.08);
}}
.rx-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 0.85rem;
}}
.rx-btn {{
  background: var(--accent-primary);
  color: #0f172a;
  border: none;
  padding: 0.5rem 0.95rem;
  border-radius: 6px;
  font-weight: 600;
  cursor: pointer;
}}
.rx-input {{
  background: rgba(15, 23, 42, 0.06);
  color: inherit;
  border: 1px solid rgba(148, 163, 184, 0.4);
  border-radius: 6px;
  padding: 0.45rem 0.75rem;
  width: 100%;
  box-sizing: border-box;
}}
.rx-error {{ color: #e11d48; font-size: 0.875rem; margin-top: 0.5rem; }}
"""

        # Build typed API client pointing STRICTLY to reconstructed backend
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
                    "epistemicStatus": ep.epistemic_status.value,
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

        corr_by_sel: dict[str, int] = {}
        ep_index_by_sig = {f"{ep['method']} {ep['path']}": ep["id"] for ep in endpoint_specs}
        for corr in network_report.correlations:
            if corr.endpoint_signatures:
                sig = corr.endpoint_signatures[0]
                if sig in ep_index_by_sig:
                    corr_by_sel[corr.element_identifier] = int(ep_index_by_sig[sig])

        routes_meta = [
            {
                "route": p.route_path,
                "title": p.title or p.route_path,
                "sections": list(p.sections or [])[:12],
                "links": [
                    {
                        "label": c.name or c.text or c.href or "",
                        "href": c.href or "",
                        "zone": c.attributes.get("zone", "main"),
                    }
                    for c in p.controls
                    if c.visible and c.kind in {ControlKind.LINK, ControlKind.MENU_ITEM} and c.href
                ][:18],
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
                    if c.visible and c.kind not in {ControlKind.LINK, ControlKind.MENU_ITEM}
                ][:24],
            }
            for p in discovery.pages[:40]
        ] or [{"route": "/", "title": "Home", "sections": [], "links": [], "controls": []}]

        entities_meta = [
            {
                "name": ent.name,
                "table": _table_name(ent.name),
                "crudPath": f"/api/{_table_name(ent.name)}",
                "fields": [
                    {"name": _safe_identifier(f.name), "type": f.field_type, "required": f.required}
                    for f in ent.fields
                ],
            }
            for ent in ir.entities
        ]

        blueprint_ts = f"""/* Reconstructed structural blueprint observed across discovered pages. */

export interface EndpointSpec {{
  id: number;
  fnName: string;
  method: string;
  path: string;
  epistemicStatus: string;
  fields: string[];
}}

export interface RouteSpec {{
  route: string;
  title: string;
  sections: Array<{{ heading: string; summary: string; href: string }}>;
  links: Array<{{ label: string; href: string; zone: string }}>;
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

export interface EntitySpec {{
  name: string;
  table: string;
  crudPath: string;
  fields: Array<{{ name: string; type: string; required: boolean }}>;
}}

export const SITE_TITLE = {json.dumps(site_title)};
export const SITE_DESCRIPTION = {json.dumps(meta_desc)};
export const TECHNOLOGIES: string[] = {json.dumps([t.name for t in discovery.technologies])};
export const ROUTES: RouteSpec[] = {json.dumps(routes_meta, indent=2)};
export const ENTITIES: EntitySpec[] = {json.dumps(entities_meta, indent=2)};
export const ENDPOINTS: EndpointSpec[] = {json.dumps(endpoint_specs, indent=2)};
"""

        entity_explorer_tsx = """import { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { ENTITIES } from "../data/blueprint";

export default function EntityExplorer() {
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [searchQ, setSearchQ] = useState("");
  const [rows, setRows] = useState<Array<Record<string, unknown>>>([]);
  const [newRow, setNewRow] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);

  const entity = ENTITIES[selectedIdx];

  async function fetchRows() {
    if (!entity) return;
    setErr(null);
    try {
      const qParam = searchQ ? `?q=${encodeURIComponent(searchQ)}` : "";
      const res = await apiRequest<{ items?: Array<Record<string, unknown>> }>(
        "GET",
        `${entity.crudPath}${qParam}`
      );
      setRows(res.items ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to load entity records");
    }
  }

  useEffect(() => {
    void fetchRows();
  }, [selectedIdx]);

  async function createRecord(e: React.FormEvent) {
    e.preventDefault();
    if (!entity) return;
    setErr(null);
    const payload: Record<string, unknown> = {};
    for (const f of entity.fields) {
      if (f.name === "id") continue;
      const raw = newRow[f.name];
      if (raw !== undefined && raw !== "") {
        payload[f.name] =
          f.type === "integer"
            ? parseInt(raw, 10)
            : f.type === "number"
              ? parseFloat(raw)
              : f.type === "boolean"
                ? raw === "true"
                : raw;
      }
    }
    try {
      await apiRequest("POST", entity.crudPath, payload);
      setNewRow({});
      await fetchRows();
    } catch (error) {
      setErr(error instanceof Error ? error.message : "Create failed");
    }
  }

  if (ENTITIES.length === 0) {
    return <p>No relational entities inferred for this target yet.</p>;
  }

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
        {ENTITIES.map((ent, idx) => (
          <button
            key={ent.table}
            className="rx-btn"
            style={{ opacity: idx === selectedIdx ? 1 : 0.55 }}
            onClick={() => setSelectedIdx(idx)}
          >
            {ent.name} ({ent.fields.length} cols)
          </button>
        ))}
      </div>

      {entity && (
        <>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <input
              className="rx-input"
              placeholder={`Search ${entity.table}...`}
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
            />
            <button className="rx-btn" onClick={() => void fetchRows()}>
              Query
            </button>
          </div>

          <form onSubmit={createRecord} className="rx-grid">
            {entity.fields
              .filter((f) => f.name !== "id")
              .slice(0, 6)
              .map((f) => (
                <input
                  key={f.name}
                  className="rx-input"
                  placeholder={`${f.name} (${f.type})`}
                  value={newRow[f.name] ?? ""}
                  onChange={(e) => setNewRow({ ...newRow, [f.name]: e.target.value })}
                />
              ))}
            <button type="submit" className="rx-btn">
              Insert Row
            </button>
          </form>

          {err && <div className="rx-error">{err}</div>}

          <div style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
              <thead>
                <tr>
                  {Object.keys(rows[0] ?? { id: 1 }).map((col) => (
                    <th
                      key={col}
                      style={{
                        textAlign: "left",
                        borderBottom: "1px solid rgba(148,163,184,0.3)",
                        padding: "0.4rem",
                      }}
                    >
                      {col}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    {Object.keys(rows[0] ?? { id: 1 }).map((col) => (
                      <td
                        key={col}
                        style={{
                          borderBottom: "1px solid rgba(148,163,184,0.15)",
                          padding: "0.4rem",
                        }}
                      >
                        {String(r[col] ?? "")}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
"""

        app_tsx = """import { useState } from "react";
import { apiRequest } from "./api/client";
import EntityExplorer from "./components/EntityExplorer";
import {
  ENDPOINTS,
  ROUTES,
  SITE_DESCRIPTION,
  SITE_TITLE,
  TECHNOLOGIES,
  type EndpointSpec,
} from "./data/blueprint";

export default function App() {
  const [activeRoute, setActiveRoute] = useState<string>(ROUTES[0]?.route ?? "/");
  const [studioTab, setStudioTab] = useState<"ui" | "backend">("ui");
  const [formState, setFormState] = useState<Record<string, unknown>>({});
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<unknown>(null);

  const currentView = ROUTES.find((r) => r.route === activeRoute) ?? ROUTES[0];

  async function invokeEndpoint(ep: EndpointSpec) {
    setLoading(true);
    setError(null);
    try {
      const path = ep.path.replace("{id}", "1").replace("{item_id}", "1");
      const data = await apiRequest(ep.method, path, formState);
      setResult(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div>
      <header className="rx-header">
        <div
          className="rx-container"
          style={{
            padding: 0,
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "space-between",
            alignItems: "center",
            gap: "0.75rem",
          }}
        >
          <div>
            <h1 style={{ margin: 0, fontSize: "1.2rem" }}>{SITE_TITLE}</h1>
            {SITE_DESCRIPTION && (
              <p style={{ margin: "0.2rem 0 0", fontSize: "0.8rem", opacity: 0.8 }}>
                {SITE_DESCRIPTION}
              </p>
            )}
          </div>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <button
              className="rx-btn"
              style={{ opacity: studioTab === "ui" ? 1 : 0.6 }}
              onClick={() => setStudioTab("ui")}
            >
              Reconstructed UI ({ROUTES.length} routes)
            </button>
            <button
              className="rx-btn"
              style={{ opacity: studioTab === "backend" ? 1 : 0.6 }}
              onClick={() => setStudioTab("backend")}
            >
              Backend & SQLite Studio ({ENDPOINTS.length} APIs)
            </button>
          </div>
        </div>
      </header>

      <main className="rx-container">
        <nav
          style={{
            display: "flex",
            gap: "0.5rem",
            flexWrap: "wrap",
            marginBottom: "1.25rem",
          }}
        >
          {ROUTES.slice(0, 14).map((r) => (
            <button
              key={r.route}
              className="rx-btn"
              style={{ opacity: r.route === activeRoute ? 1 : 0.6 }}
              onClick={() => {
                setActiveRoute(r.route);
                setStudioTab("ui");
              }}
            >
              {r.title || r.route}
            </button>
          ))}
        </nav>

        {TECHNOLOGIES.length > 0 && (
          <div style={{ marginBottom: "1rem", fontSize: "0.8rem", opacity: 0.85 }}>
            Detected Stack: {TECHNOLOGIES.join(" · ")}
          </div>
        )}

        {studioTab === "ui" ? (
          <>
            {currentView && currentView.sections.length > 0 && (
              <section className="rx-card">
                <h2 style={{ marginTop: 0 }}>{currentView.title} — Extracted Sections</h2>
                <div className="rx-grid">
                  {currentView.sections.map((sec, i) => (
                    <div key={i} className="rx-card" style={{ marginBottom: 0 }}>
                      <h3 style={{ margin: "0 0 0.4rem", fontSize: "1rem" }}>{sec.heading}</h3>
                      <p style={{ margin: 0, fontSize: "0.85rem", opacity: 0.85 }}>
                        {sec.summary}
                      </p>
                    </div>
                  ))}
                </div>
              </section>
            )}

            <section className="rx-card">
              <h2 style={{ marginTop: 0 }}>
                {currentView?.title} — Interactive Controls ({currentView?.controls.length ?? 0})
              </h2>
              <div style={{ display: "grid", gap: "0.75rem" }}>
                {currentView?.controls.map((ctrl) => (
                  <div key={ctrl.id}>
                    <label style={{ display: "block", marginBottom: "0.25rem", fontSize: "0.875rem" }}>
                      {ctrl.label}
                    </label>
                    {ctrl.kind === "switch" || ctrl.kind === "checkbox" || ctrl.kind === "radio" ? (
                      <input
                        type="checkbox"
                        checked={Boolean(formState[ctrl.label])}
                        onChange={(e) =>
                          setFormState({ ...formState, [ctrl.label]: e.target.checked })
                        }
                      />
                    ) : ctrl.kind === "slider" ? (
                      <input
                        type="range"
                        min={ctrl.min ?? 0}
                        max={ctrl.max ?? 100}
                        value={Number(formState[ctrl.label] ?? ctrl.min ?? 0)}
                        onChange={(e) =>
                          setFormState({ ...formState, [ctrl.label]: Number(e.target.value) })
                        }
                      />
                    ) : ctrl.kind === "dropdown" ? (
                      <select
                        className="rx-input"
                        value={String(formState[ctrl.label] ?? ctrl.options[0] ?? "")}
                        onChange={(e) =>
                          setFormState({ ...formState, [ctrl.label]: e.target.value })
                        }
                      >
                        {ctrl.options.map((opt) => (
                          <option key={opt} value={opt}>
                            {opt}
                          </option>
                        ))}
                      </select>
                    ) : ctrl.kind === "button" || ctrl.kind === "tab" ? (
                      <button
                        className="rx-btn"
                        disabled={loading}
                        onClick={() => {
                          const ep =
                            ENDPOINTS.find((item) => item.id === ctrl.targetEndpointId) ??
                            ENDPOINTS[0];
                          if (ep) void invokeEndpoint(ep);
                        }}
                      >
                        {ctrl.label}
                      </button>
                    ) : (
                      <input
                        className="rx-input"
                        value={String(formState[ctrl.label] ?? "")}
                        onChange={(e) =>
                          setFormState({ ...formState, [ctrl.label]: e.target.value })
                        }
                      />
                    )}
                  </div>
                ))}
              </div>
            </section>
          </>
        ) : (
          <section className="rx-card">
            <h2 style={{ marginTop: 0 }}>Reconstructed SQLite Persistence Explorer</h2>
            <EntityExplorer />
          </section>
        )}

        <section className="rx-card">
          <h3>Reconstructed Backend API Operations</h3>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem" }}>
            {ENDPOINTS.map((ep) => (
              <button
                key={ep.id}
                className="rx-btn"
                disabled={loading}
                onClick={() => void invokeEndpoint(ep)}
              >
                {ep.method} {ep.path} [{ep.epistemicStatus}]
              </button>
            ))}
          </div>
          {loading && <p>Executing request against reconstructed backend...</p>}
          {error && <div className="rx-error">Error: {error}</div>}
          {result !== null && (
            <pre style={{ marginTop: "1rem", overflowX: "auto" }}>
              {JSON.stringify(result, null, 2)}
            </pre>
          )}
        </section>
      </main>
    </div>
  );
}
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
        (styles_dir / "theme.css").write_text(theme_css, encoding="utf-8")
        (api_dir / "client.ts").write_text("\n".join(client_lines) + "\n", encoding="utf-8")
        (data_dir / "blueprint.ts").write_text(blueprint_ts, encoding="utf-8")
        (components_dir / "EntityExplorer.tsx").write_text(entity_explorer_tsx, encoding="utf-8")
        (src_dir / "App.tsx").write_text(app_tsx, encoding="utf-8")
        (src_dir / "main.tsx").write_text(main_tsx, encoding="utf-8")

        return {
            "framework": self.target_framework,
            "routes_generated": len(routes_meta),
            "endpoints_wired": len(endpoint_specs),
            "entities_wired": len(entities_meta),
            "files": [
                "package.json",
                "tsconfig.json",
                "vite.config.ts",
                "index.html",
                "src/styles/theme.css",
                "src/api/client.ts",
                "src/data/blueprint.ts",
                "src/components/EntityExplorer.tsx",
                "src/App.tsx",
                "src/main.tsx",
            ],
        }
