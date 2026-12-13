"""Extracts observable API routes, GraphQL endpoints, and schemas from public JS & HTML forms."""

import re
from typing import Any
from urllib.parse import urljoin, urlparse

from core.domain.discovery import ControlKind, DiscoveredControl, PageSnapshot
from core.exceptions import PolicyViolationError
from core.network.schema_inferrer import normalize_api_path
from core.security.policy import SecurityPolicyEngine
from core.verification.sandbox import safe_http_request

_FETCH_RE = re.compile(
    r"""(?:fetch|axios(?:\.(?:get|post|put|patch|delete))?)\(\s*['"`]((?:https?://[^'"`\s]+|/[A-Za-z0-9_.\-/{}:?=&#]+))['"`](?:\s*,\s*\{[^}]{0,220}method\s*:\s*['"]([A-Za-z]+)['"])?""",
    re.IGNORECASE,
)
_API_LITERAL_RE = re.compile(
    r"""['"`](/(?:api|v[1-9]|graphql|rest|rpc|gql)(?:/[A-Za-z0-9_.\-{}:]+)*)['"`]"""
)


def _control_to_json_schema_prop(ctrl: DiscoveredControl) -> dict[str, Any]:
    it = (ctrl.input_type or "").lower()
    if ctrl.kind in {ControlKind.SWITCH, ControlKind.CHECKBOX, ControlKind.RADIO}:
        return {"type": "boolean"}
    if ctrl.kind == ControlKind.SLIDER or it in {"number", "range"}:
        prop: dict[str, Any] = {"type": "number"}
        if ctrl.min_value is not None:
            prop["minimum"] = ctrl.min_value
        if ctrl.max_value is not None:
            prop["maximum"] = ctrl.max_value
        return prop
    if it == "integer":
        return {"type": "integer"}
    if ctrl.options:
        return {"type": "string", "enum": [o for o in ctrl.options if o][:20]}
    return {"type": "string"}


def extract_endpoints_from_js(
    js_text: str, *, source_url: str, base_origin: str
) -> list[dict[str, Any]]:
    """Extract client-visible API paths and HTTP methods from public JS code."""
    results: dict[tuple[str, str], dict[str, Any]] = {}
    snippet = js_text[:300_000]

    for m in _FETCH_RE.finditer(snippet):
        full_call = m.group(0).lower()
        raw_target = m.group(1).strip()
        explicit_method = (m.group(2) or "").upper()
        if not explicit_method:
            if "axios.post" in full_call:
                explicit_method = "POST"
            elif "axios.put" in full_call:
                explicit_method = "PUT"
            elif "axios.patch" in full_call:
                explicit_method = "PATCH"
            elif "axios.delete" in full_call:
                explicit_method = "DELETE"
            else:
                explicit_method = "GET"

        resolved = urljoin(base_origin, raw_target)
        parsed = urlparse(resolved)
        if not parsed.path or parsed.path.endswith((".js", ".css", ".png", ".svg", ".ico")):
            continue
        norm_path = normalize_api_path(parsed.path)
        origin = (
            f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else base_origin
        )
        key = (explicit_method, norm_path)
        if key not in results:
            results[key] = {
                "method": explicit_method,
                "path_template": norm_path,
                "base_url": origin,
                "source": "public_js_bundle",
                "evidence_ref": source_url,
                "request_schema": {},
            }

    for m in _API_LITERAL_RE.finditer(snippet):
        raw_path = m.group(1)
        if raw_path.endswith((".js", ".css", ".png", ".svg", ".woff2")):
            continue
        norm_path = normalize_api_path(raw_path)
        if any(k[1] == norm_path for k in results):
            continue
        results[("GET", norm_path)] = {
            "method": "GET",
            "path_template": norm_path,
            "base_url": base_origin,
            "source": "public_js_literal",
            "evidence_ref": source_url,
            "request_schema": {},
        }

    return list(results.values())


def extract_endpoints_from_forms(pages: list[PageSnapshot]) -> list[dict[str, Any]]:
    """Derive inferred endpoints and typed request schemas from discovered HTML/SPA forms."""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for page in pages:
        controls_by_id = {c.control_id: c for c in page.controls}
        parsed_page = urlparse(page.url)
        page_origin = (
            f"{parsed_page.scheme}://{parsed_page.netloc}"
            if parsed_page.scheme and parsed_page.netloc
            else ""
        )
        for form in page.forms:
            method = (form.method or "GET").upper()
            if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                method = "GET"
            action_url = urljoin(page.url, form.action) if form.action else page.url
            parsed_act = urlparse(action_url)
            path_tmpl = normalize_api_path(parsed_act.path or "/")
            base_url = (
                f"{parsed_act.scheme}://{parsed_act.netloc}"
                if parsed_act.scheme and parsed_act.netloc
                else page_origin
            )
            props: dict[str, Any] = {}
            req_fields: list[str] = []
            for fid in form.field_ids:
                ctrl = controls_by_id.get(fid)
                if ctrl is None:
                    continue
                fname = (
                    ctrl.attributes.get("name")
                    or ctrl.attributes.get("id")
                    or ctrl.name
                    or ctrl.control_id
                )
                clean_name = "".join(
                    ch if ch.isalnum() or ch == "_" else "_" for ch in fname.strip()
                ).strip("_")
                if not clean_name:
                    clean_name = ctrl.control_id
                props[clean_name] = _control_to_json_schema_prop(ctrl)
                req_fields.append(clean_name)

            if not props and path_tmpl == "/":
                continue
            key = (method, path_tmpl)
            if key not in out:
                out[key] = {
                    "method": method,
                    "path_template": path_tmpl,
                    "base_url": base_url,
                    "source": "html_form",
                    "evidence_ref": page.url,
                    "request_schema": (
                        {"type": "object", "properties": props, "required": req_fields}
                        if props
                        else {}
                    ),
                }
    return list(out.values())


async def analyze_public_assets(
    pages: list[PageSnapshot],
    policy: SecurityPolicyEngine,
    *,
    fetch_bundles: bool = True,
) -> list[dict[str, Any]]:
    """Aggregate inferred API/form/JS-bundle endpoints observed across discovered pages."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}

    for item in extract_endpoints_from_forms(pages):
        merged[(item["method"], item["path_template"])] = item

    # Inspect any inline JS hints extracted during Playwright DOM capture
    for page in pages[:12]:
        for sp in page.structured_payloads:
            if isinstance(sp, dict) and sp.get("source") == "inline_js":
                for item in sp.get("endpoints", []):
                    if isinstance(item, dict) and item.get("path_template"):
                        merged.setdefault(
                            (str(item.get("method", "GET")), str(item["path_template"])),
                            item,
                        )

    if not fetch_bundles:
        return list(merged.values())

    # Fetch up to 6 authorized same-scope JS bundles cleanly via safe_http_request
    seen_scripts: set[str] = set()
    bundle_candidates: list[tuple[str, str]] = []
    for page in pages:
        parsed_p = urlparse(page.url)
        origin = (
            f"{parsed_p.scheme}://{parsed_p.netloc}" if parsed_p.scheme and parsed_p.netloc else ""
        )
        for src in page.scripts:
            abs_src = urljoin(page.url, src)
            if abs_src in seen_scripts:
                continue
            seen_scripts.add(abs_src)
            try:
                validated = policy.validate_url(abs_src)
                bundle_candidates.append((validated, origin))
            except PolicyViolationError:
                continue

    for script_url, origin in bundle_candidates[:6]:
        try:
            resp = await safe_http_request(
                policy=policy,
                method="GET",
                url=script_url,
                timeout_sec=2.5,
            )
            if resp.status_code < 400 and resp.text:
                for item in extract_endpoints_from_js(
                    resp.text, source_url=script_url, base_origin=origin
                ):
                    merged.setdefault((item["method"], item["path_template"]), item)
        except Exception:
            continue

    return list(merged.values())
