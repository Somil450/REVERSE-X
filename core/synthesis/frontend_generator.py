"""Independent React + TypeScript frontend synthesizer wired to the reconstructed backend."""

import json
import re
from pathlib import Path
from typing import Any

from core.domain.behavior import BehavioralIR
from core.domain.discovery import ControlKind, DiscoveryResult
from core.domain.network import NetworkIntelligenceReport
from core.synthesis.db_generator import _safe_identifier, _table_name


def _parse_rgb(val: str | None) -> tuple[int, int, int] | None:
    if not val:
        return None
    s = val.strip().lower()
    if s in {"transparent", "rgba(0, 0, 0, 0)", "inherit", "initial"}:
        return None
    m_hex = re.fullmatch(r"#([0-9a-f]{6})", s)
    if m_hex:
        h = m_hex.group(1)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    m_rgb = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)", s)
    if m_rgb:
        alpha = float(m_rgb.group(4)) if m_rgb.group(4) is not None else 1.0
        if alpha <= 0.05:
            return None
        return (int(m_rgb.group(1)), int(m_rgb.group(2)), int(m_rgb.group(3)))
    return None


def _luminance(rgb: tuple[int, int, int]) -> float:
    def _ch(v: int) -> float:
        x = v / 255.0
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4

    return 0.2126 * _ch(rgb[0]) + 0.7152 * _ch(rgb[1]) + 0.0722 * _ch(rgb[2])


def _valid_css_color(val: str | None, fallback: str) -> str:
    if not val:
        return fallback
    cleaned = val.strip()
    if cleaned.lower() in {"transparent", "rgba(0, 0, 0, 0)", "inherit", "initial"}:
        return fallback
    if _parse_rgb(cleaned) is None and not cleaned.startswith("#"):
        return fallback
    return cleaned


def _build_contrast_tokens(discovery: DiscoveryResult) -> dict[str, str]:
    raw_bg: str | None = None
    raw_fg: str | None = None
    raw_hdr: str | None = None
    raw_acc: str | None = None
    font_family = "system-ui, -apple-system, sans-serif"
    meta_desc = ""

    for page in discovery.pages:
        t = page.theme_tokens or {}
        if not raw_bg:
            cand = _valid_css_color(t.get("backgroundColor"), "")
            if cand:
                raw_bg = cand
        if not raw_fg:
            cand = _valid_css_color(t.get("textColor"), "")
            if cand:
                raw_fg = cand
        if not raw_hdr:
            cand = _valid_css_color(t.get("headerBg"), "")
            if cand:
                raw_hdr = cand
        if not raw_acc:
            cand = _valid_css_color(t.get("accentColor"), "")
            rgb_acc = _parse_rgb(cand)
            if cand and rgb_acc not in {(0, 0, 238), (85, 26, 139), (0, 0, 0), (255, 255, 255)}:
                raw_acc = cand
        if t.get("fontFamily"):
            font_family = t["fontFamily"]
        if t.get("metaDescription") and not meta_desc:
            meta_desc = t["metaDescription"]

    bg = raw_bg or "#0f172a"
    bg_rgb = _parse_rgb(bg) or (15, 23, 42)
    is_dark = _luminance(bg_rgb) < 0.45

    fg_rgb = _parse_rgb(raw_fg)
    if fg_rgb is None:
        fg = "#f1f5f9" if is_dark else "#0f172a"
    else:
        fg_lum = _luminance(fg_rgb)
        bg_lum = _luminance(bg_rgb)
        contrast = (max(fg_lum, bg_lum) + 0.05) / (min(fg_lum, bg_lum) + 0.05)
        fg = raw_fg if (contrast >= 4.5 and raw_fg) else ("#f1f5f9" if is_dark else "#0f172a")

    hdr = raw_hdr or ("#1e293b" if is_dark else "#f8fafc")
    acc = raw_acc or "#0284c7"
    acc_rgb = _parse_rgb(acc) or (2, 132, 199)
    acc_fg = "#0f172a" if _luminance(acc_rgb) > 0.45 else "#ffffff"

    return {
        "bg": bg,
        "fg": fg,
        "muted": "#94a3b8" if is_dark else "#475569",
        "header": hdr,
        "card": "rgba(255, 255, 255, 0.04)" if is_dark else "#ffffff",
        "input": "rgba(255, 255, 255, 0.06)" if is_dark else "#f1f5f9",
        "border": "rgba(148, 163, 184, 0.25)" if is_dark else "#cbd5e1",
        "accent": acc,
        "accent_fg": acc_fg,
        "font": font_family,
        "meta_desc": meta_desc,
    }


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

        tokens = _build_contrast_tokens(discovery)
        meta_desc = tokens["meta_desc"]
        font_family = tokens["font"]
        if font_family == "system-ui, -apple-system, sans-serif":
            for page in discovery.pages:
                for ctrl in page.controls:
                    if ctrl.computed_style.get("fontFamily"):
                        font_family = ctrl.computed_style["fontFamily"]
                        break
                break

        ui_pages = [
            p
            for p in discovery.pages
            if not p.route_path.lower().endswith((".xml", ".xml.gz", ".gz", ".json", ".txt"))
        ] or discovery.pages
        ranked_pages = sorted(
            ui_pages,
            key=lambda p: (
                0 if p.route_path in {"/", ""} else 1,
                -(len(p.controls) * 2 + len(p.sections) * 2),
            ),
        )
        site_title = (
            next((p.title for p in ranked_pages if p.title), "")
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
  --bg-surface: {tokens["bg"]};
  --fg-primary: {tokens["fg"]};
  --fg-muted: {tokens["muted"]};
  --bg-header: {tokens["header"]};
  --bg-card: {tokens["card"]};
  --bg-input: {tokens["input"]};
  --border-subtle: {tokens["border"]};
  --accent-primary: {tokens["accent"]};
  --accent-fg: {tokens["accent_fg"]};
  --font-base: {font_family};
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  font-family: var(--font-base);
  background: var(--bg-surface);
  color: var(--fg-primary);
  line-height: 1.5;
}}
.rx-header {{
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-header);
  padding: 0.9rem 1.5rem;
}}
.rx-container {{ max-width: 1280px; margin: 0 auto; padding: 1.25rem; }}
.rx-shell {{
  max-width: 1360px;
  margin: 0 auto;
  display: grid;
  grid-template-columns: 230px minmax(0, 1fr);
  gap: 1.25rem;
  padding: 1.25rem;
}}
@media (max-width: 860px) {{
  .rx-shell {{ grid-template-columns: 1fr; }}
}}
.rx-sidebar {{
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  border-right: 1px solid var(--border-subtle);
  padding-right: 1rem;
}}
.rx-nav-item {{
  background: transparent;
  color: var(--fg-primary);
  border: 1px solid transparent;
  text-align: left;
  padding: 0.55rem 0.75rem;
  border-radius: 8px;
  font-size: 0.85rem;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.rx-nav-item:hover {{ background: var(--bg-card); border-color: var(--border-subtle); }}
.rx-nav-item-active {{
  background: var(--accent-primary);
  color: var(--accent-fg);
  font-weight: 600;
}}
.rx-card {{
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  padding: 1.1rem;
  margin-bottom: 1rem;
  background: var(--bg-card);
}}
.rx-media-card {{
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  overflow: hidden;
  background: var(--bg-card);
  display: flex;
  flex-direction: column;
  cursor: pointer;
  transition: transform 0.12s ease, border-color 0.12s ease;
}}
.rx-media-card:hover {{
  border-color: var(--accent-primary);
  transform: translateY(-2px);
}}
.rx-thumb {{
  height: 128px;
  background: linear-gradient(135deg, var(--bg-header), var(--accent-primary));
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  padding: 0.65rem 0.8rem;
  color: var(--accent-fg);
  font-size: 0.75rem;
  font-weight: 600;
}}
.rx-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 1rem;
}}
.rx-btn {{
  background: var(--accent-primary);
  color: var(--accent-fg);
  border: none;
  padding: 0.5rem 0.95rem;
  border-radius: 8px;
  font-weight: 600;
  font-size: 0.85rem;
  cursor: pointer;
}}
.rx-pill {{
  background: var(--bg-card);
  color: var(--fg-primary);
  border: 1px solid var(--border-subtle);
  padding: 0.4rem 0.8rem;
  border-radius: 999px;
  font-size: 0.8rem;
  cursor: pointer;
}}
.rx-pill-active {{
  background: var(--accent-primary);
  color: var(--accent-fg);
  border-color: transparent;
  font-weight: 600;
}}
.rx-input {{
  background: var(--bg-input);
  color: var(--fg-primary);
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  padding: 0.5rem 0.75rem;
  width: 100%;
}}
.rx-error {{ color: #fb7185; font-size: 0.875rem; margin-top: 0.5rem; }}
"""

        # Build typed API client pointing STRICTLY to reconstructed backend
        client_lines = [
            "/* Independent API client wired exclusively to the reconstructed backend. */",
            "",
            "const metaEnv = (import.meta as unknown as { env?: Record<string, string> }).env;",
            "const BASE_URL = metaEnv?.VITE_BACKEND_URL ?? 'http://127.0.0.1:8001';",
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

        routes_meta = []
        seen_routes: set[str] = set()
        for p in ranked_pages:
            if p.route_path in seen_routes:
                continue
            seen_routes.add(p.route_path)
            seen_links: set[tuple[str, str]] = set()
            page_links: list[dict[str, str]] = []
            for c in p.controls:
                if c.visible and c.kind in {ControlKind.LINK, ControlKind.MENU_ITEM} and c.href:
                    lbl = (c.name or c.text or c.href).strip()
                    if len(lbl) > 80:
                        lbl = lbl[:77] + "..."
                    key = (lbl, c.href)
                    if key not in seen_links:
                        seen_links.add(key)
                        page_links.append(
                            {
                                "label": lbl,
                                "href": c.href,
                                "zone": c.attributes.get("zone", "main"),
                            }
                        )
            routes_meta.append(
                {
                    "route": p.route_path,
                    "title": p.title or p.route_path,
                    "sections": list(p.sections or [])[:16],
                    "links": page_links[:24],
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
            )
            if len(routes_meta) >= 40:
                break
        if not routes_meta:
            routes_meta = [
                {"route": "/", "title": "Home", "sections": [], "links": [], "controls": []}
            ]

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

export const SITE_TITLE: string = {json.dumps(site_title)};
export const SITE_DESCRIPTION: string = {json.dumps(meta_desc)};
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

        app_tsx = r"""import { useState } from "react";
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
  const [filterText, setFilterText] = useState<string>("");
  const [selectedCard, setSelectedCard] = useState<{ heading: string; summary: string; href: string } | null>(null);
  const [formState, setFormState] = useState<Record<string, unknown>>({});
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<unknown>(null);

  const currentView = ROUTES.find((r) => r.route === activeRoute) ?? ROUTES[0];
  const q = filterText.trim().toLowerCase();
  const visibleSections = (currentView?.sections ?? []).filter(
    (s) => !q || s.heading.toLowerCase().includes(q) || s.summary.toLowerCase().includes(q)
  );
  const allControls = (currentView?.controls ?? []).filter(
    (c) =>
      !["skip navigation", "skip to content", "back"].includes(c.label.trim().toLowerCase()) &&
      c.kind !== "search"
  );
  const visibleLinks = (currentView?.links ?? []).filter(
    (l) => !q || l.label.toLowerCase().includes(q) || l.href.toLowerCase().includes(q)
  );

  function navigateToHref(href: string) {
    const cleaned = href.replace(/^https?:\/\/[^/]+/, "") || "/";
    const match = ROUTES.find((r) => r.route === cleaned || cleaned.startsWith(r.route + "?"));
    if (match) {
      setActiveRoute(match.route);
      setSelectedCard(null);
      setStudioTab("ui");
    }
  }

  async function invokeEndpoint(ep: EndpointSpec, overrideBody?: Record<string, unknown>) {
    setLoading(true);
    setError(null);
    try {
      const path = ep.path.replace("{id}", "1").replace("{item_id}", "1");
      const data = await apiRequest(ep.method, path, overrideBody ?? formState);
      setResult(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setLoading(false);
    }
  }

  async function handleGlobalSearch(e: React.FormEvent) {
    e.preventDefault();
    if (!filterText.trim()) return;
    const searchEp =
      ENDPOINTS.find((ep) => /search|results|browse|query/i.test(ep.path)) ?? ENDPOINTS[0];
    if (searchEp) {
      await invokeEndpoint(searchEp, { query: filterText.trim(), q: filterText.trim() });
    }
  }

  return (
    <div>
      <header className="rx-header">
        <div
          style={{
            maxWidth: "1360px",
            margin: "0 auto",
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "space-between",
            alignItems: "center",
            gap: "0.75rem",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", minWidth: "200px" }}>
            <div
              style={{
                width: "34px",
                height: "34px",
                borderRadius: "8px",
                background: "var(--accent-primary)",
                color: "var(--accent-fg)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontWeight: 700,
              }}
            >
              {SITE_TITLE.slice(0, 1).toUpperCase()}
            </div>
            <div>
              <h1 style={{ margin: 0, fontSize: "1.1rem" }}>{SITE_TITLE}</h1>
              {SITE_DESCRIPTION && (
                <p style={{ margin: 0, fontSize: "0.75rem", color: "var(--fg-muted)" }}>
                  {SITE_DESCRIPTION.slice(0, 95)}
                </p>
              )}
            </div>
          </div>

          <form
            onSubmit={(e) => void handleGlobalSearch(e)}
            style={{ flex: "1 1 280px", maxWidth: "460px", display: "flex", gap: "0.45rem" }}
          >
            <input
              type="search"
              className="rx-input"
              placeholder={`Search ${SITE_TITLE}...`}
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
            />
            <button type="submit" className="rx-btn" disabled={loading}>
              Search
            </button>
          </form>

          <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
            <button
              className={`rx-pill ${studioTab === "ui" ? "rx-pill-active" : ""}`}
              onClick={() => setStudioTab("ui")}
            >
              App ({ROUTES.length} Views)
            </button>
            <button
              className={`rx-pill ${studioTab === "backend" ? "rx-pill-active" : ""}`}
              onClick={() => setStudioTab("backend")}
            >
              API &amp; SQLite ({ENDPOINTS.length})
            </button>
          </div>
        </div>
      </header>

      <div className="rx-shell">
        <aside className="rx-sidebar">
          <div style={{ fontSize: "0.72rem", fontWeight: 700, color: "var(--fg-muted)", padding: "0 0.5rem 0.25rem", textTransform: "uppercase" }}>
            Navigation
          </div>
          {ROUTES.slice(0, 12).map((r) => (
            <button
              key={r.route}
              className={`rx-nav-item ${r.route === activeRoute && studioTab === "ui" ? "rx-nav-item-active" : ""}`}
              onClick={() => {
                setActiveRoute(r.route);
                setSelectedCard(null);
                setStudioTab("ui");
              }}
              title={r.route}
            >
              {r.title || r.route}
            </button>
          ))}
          {visibleLinks.length > 0 && (
            <>
              <div style={{ fontSize: "0.72rem", fontWeight: 700, color: "var(--fg-muted)", padding: "0.75rem 0.5rem 0.25rem", textTransform: "uppercase" }}>
                Quick Links
              </div>
              {visibleLinks.slice(0, 10).map((lnk, idx) => (
                <button
                  key={`${lnk.href}-${idx}`}
                  className="rx-nav-item"
                  onClick={() => navigateToHref(lnk.href)}
                  title={lnk.href}
                >
                  {lnk.label}
                </button>
              ))}
            </>
          )}
        </aside>

        <main style={{ minWidth: 0 }}>
          {studioTab === "ui" ? (
            <>
              {selectedCard && (
                <section className="rx-card" style={{ borderColor: "var(--accent-primary)" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", marginBottom: "0.65rem" }}>
                    <h2 style={{ margin: 0, fontSize: "1.15rem" }}>{selectedCard.heading}</h2>
                    <button className="rx-pill" onClick={() => setSelectedCard(null)}>
                      Close
                    </button>
                  </div>
                  <div
                    style={{
                      height: "180px",
                      borderRadius: "10px",
                      background: "linear-gradient(135deg, var(--bg-header), var(--accent-primary))",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      color: "var(--accent-fg)",
                      fontWeight: 700,
                      marginBottom: "0.75rem",
                    }}
                  >
                    {selectedCard.href || currentView?.route}
                  </div>
                  <p style={{ margin: "0 0 0.65rem", fontSize: "0.9rem", color: "var(--fg-muted)" }}>
                    {selectedCard.summary}
                  </p>
                  {selectedCard.href && (
                    <button
                      className="rx-btn"
                      onClick={() => navigateToHref(selectedCard.href)}
                    >
                      Open Linked View
                    </button>
                  )}
                </section>
              )}

              {visibleSections.length > 0 && (
                <section style={{ marginBottom: "1.25rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.75rem" }}>
                    <h2 style={{ margin: 0, fontSize: "1.1rem" }}>
                      {currentView?.title || "Home"}
                    </h2>
                    <span style={{ fontSize: "0.78rem", color: "var(--fg-muted)" }}>
                      {visibleSections.length} items
                    </span>
                  </div>
                  <div className="rx-grid">
                    {visibleSections.map((sec, i) => (
                      <div
                        key={i}
                        className="rx-media-card"
                        onClick={() => setSelectedCard(sec)}
                      >
                        <div className="rx-thumb">
                          <span>{sec.href ? sec.href.split("?")[0].slice(0, 26) : currentView?.route}</span>
                          <span>Open</span>
                        </div>
                        <div style={{ padding: "0.85rem" }}>
                          <h3 style={{ margin: "0 0 0.35rem", fontSize: "0.95rem" }}>{sec.heading}</h3>
                          <p style={{ margin: 0, fontSize: "0.8rem", color: "var(--fg-muted)" }}>
                            {sec.summary.slice(0, 120)}
                          </p>
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {allControls.length > 0 && (
                <section className="rx-card">
                  <h2 style={{ marginTop: 0, fontSize: "1.05rem" }}>
                    Interactive Actions &amp; Forms
                  </h2>
                  <div style={{ display: "grid", gap: "0.75rem" }}>
                    {allControls.map((ctrl) => (
                      <div key={ctrl.id}>
                        <label style={{ display: "block", marginBottom: "0.25rem", fontSize: "0.85rem", fontWeight: 500 }}>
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
                        ) : ctrl.kind === "dropdown" && ctrl.options.length > 0 ? (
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
                            type="text"
                            className="rx-input"
                            placeholder={ctrl.label}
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
              )}

              {result !== null && (
                <section className="rx-card">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <strong>Action Response</strong>
                    <button className="rx-pill" onClick={() => setResult(null)}>Clear</button>
                  </div>
                  <pre style={{ marginTop: "0.5rem", overflowX: "auto", fontSize: "0.8rem" }}>
                    {JSON.stringify(result, null, 2)}
                  </pre>
                </section>
              )}
              {error && <div className="rx-error">Error: {error}</div>}
            </>
          ) : (
            <>
              <section className="rx-card">
                <h2 style={{ marginTop: 0 }}>Reconstructed SQLite Persistence Explorer</h2>
                <EntityExplorer />
              </section>
              <section className="rx-card">
                <h3 style={{ marginTop: 0 }}>
                  Reconstructed Backend API Operations ({ENDPOINTS.length})
                </h3>
                {TECHNOLOGIES.length > 0 && (
                  <p style={{ fontSize: "0.8rem", color: "var(--fg-muted)" }}>
                    Detected Stack: {TECHNOLOGIES.join(" · ")}
                  </p>
                )}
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
                  <pre style={{ marginTop: "1rem", overflowX: "auto", fontSize: "0.8rem" }}>
                    {JSON.stringify(result, null, 2)}
                  </pre>
                )}
              </section>
            </>
          )}
        </main>
      </div>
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
