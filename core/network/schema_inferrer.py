"""Deterministic JSON schema inference, path parameterization, and OpenAPI drafting."""

import re
from typing import Any

from core.domain.models import EpistemicStatus
from core.domain.network import APIEndpoint

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_NUMERIC_RE = re.compile(r"^\d+$")
_PREF_ID_RE = re.compile(r"^[a-z]{2,6}_[0-9a-f]{6,}$", re.IGNORECASE)


def normalize_api_path(path: str) -> str:
    """Replace concrete numeric, UUID, or prefixed resource IDs with `{id}` placeholders."""
    segments = [s for s in path.split("/") if s]
    out: list[str] = []
    for seg in segments:
        if _NUMERIC_RE.match(seg) or _UUID_RE.match(seg) or _PREF_ID_RE.match(seg):
            out.append("{id}")
        else:
            out.append(seg)
    return "/" + "/".join(out)


def infer_json_schema(
    value: Any, *, _depth: int = 0, max_depth: int = 6, max_props: int = 24
) -> dict[str, Any]:
    """Infer a bounded JSON Schema fragment from a Python JSON value."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        if _depth >= max_depth:
            return {"type": "array"}
        if not value:
            return {"type": "array", "items": {}}
        item_schemas = [
            infer_json_schema(item, _depth=_depth + 1, max_depth=max_depth, max_props=max_props)
            for item in value[:3]
        ]
        merged = item_schemas[0]
        for s in item_schemas[1:]:
            merged = merge_json_schemas(
                merged, s, _depth=_depth + 1, max_depth=max_depth, max_props=max_props
            )
        return {"type": "array", "items": merged}
    if isinstance(value, dict):
        if _depth >= max_depth:
            return {"type": "object"}
        props = {
            str(k): infer_json_schema(
                v, _depth=_depth + 1, max_depth=max_depth, max_props=max_props
            )
            for k, v in list(value.items())[:max_props]
        }
        return {
            "type": "object",
            "properties": props,
            "required": sorted(props.keys()),
        }
    return {}


def merge_json_schemas(
    a: dict[str, Any],
    b: dict[str, Any],
    *,
    _depth: int = 0,
    max_depth: int = 6,
    max_props: int = 24,
) -> dict[str, Any]:
    """Merge two JSON schemas conservatively with bounded recursion depth and width."""
    if not a:
        return dict(b)
    if not b:
        return dict(a)
    if _depth >= max_depth:
        t = a.get("type") or b.get("type") or "object"
        return {"type": t}
    if a.get("type") != b.get("type"):
        ta = a.get("type", "any")
        tb = b.get("type", "any")
        la = [str(x) for x in ta] if isinstance(ta, list) else [str(ta)]
        lb = [str(x) for x in tb] if isinstance(tb, list) else [str(tb)]
        types = sorted(set(la + lb))
        return {"type": types}
    if a.get("type") == "object":
        props_a = a.get("properties", {})
        props_b = b.get("properties", {})
        all_keys = sorted(set(props_a) | set(props_b))[:max_props]
        merged_props: dict[str, Any] = {}
        for k in all_keys:
            if k in props_a and k in props_b:
                merged_props[k] = merge_json_schemas(
                    props_a[k],
                    props_b[k],
                    _depth=_depth + 1,
                    max_depth=max_depth,
                    max_props=max_props,
                )
            else:
                merged_props[k] = props_a.get(k, props_b.get(k, {}))
        req_a = set(a.get("required", []))
        req_b = set(b.get("required", []))
        return {
            "type": "object",
            "properties": merged_props,
            "required": sorted((req_a & req_b) & set(all_keys)),
        }
    if a.get("type") == "array":
        return {
            "type": "array",
            "items": merge_json_schemas(
                a.get("items", {}),
                b.get("items", {}),
                _depth=_depth + 1,
                max_depth=max_depth,
                max_props=max_props,
            ),
        }
    return dict(a)


def build_draft_openapi(
    *,
    title: str,
    target_url: str,
    endpoints: list[APIEndpoint],
) -> dict[str, Any]:
    """Generate a draft OpenAPI 3.1 specification distinguishing observed vs inferred items."""
    paths: dict[str, dict[str, Any]] = {}
    for ep in endpoints:
        path_item = paths.setdefault(ep.path_template, {})
        method_key = ep.method.lower()
        responses: dict[str, Any] = {}
        for code_str, schema in ep.response_schemas.items():
            responses[code_str] = {
                "description": f"Observed HTTP {code_str}",
                "content": {"application/json": {"schema": schema}} if schema else {},
            }
        if not responses:
            responses["200"] = {"description": "Observed response"}

        op_obj: dict[str, Any] = {
            "summary": f"{ep.method} {ep.path_template}",
            "x-epistemic-status": ep.epistemic_status.value,
            "x-observed-count": ep.observed_count,
            "x-evidence-events": ep.evidence_event_ids[:20],
            "responses": responses,
        }
        if ep.correlated_action_labels:
            op_obj["x-correlated-ui-actions"] = ep.correlated_action_labels
        if ep.request_schema:
            op_obj["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": ep.request_schema}},
            }
        if "{id}" in ep.path_template:
            op_obj["parameters"] = [
                {
                    "name": "id",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string"},
                }
            ]
        path_item[method_key] = op_obj

    return {
        "openapi": "3.1.0",
        "info": {
            "title": f"{title} — Draft Reconstructed API",
            "version": "0.1.0-draft",
            "description": (
                "Generated from authorized browser-visible traffic by REVERSE-X. "
                "Check x-epistemic-status to distinguish observed vs inferred operations."
            ),
        },
        "servers": [{"url": target_url}],
        "paths": paths,
        "x-epistemic-note": (
            f"{sum(1 for e in endpoints if e.epistemic_status == EpistemicStatus.OBSERVED)} "
            "observed, "
            f"{sum(1 for e in endpoints if e.epistemic_status == EpistemicStatus.INFERRED)} "
            "inferred"
        ),
    }
