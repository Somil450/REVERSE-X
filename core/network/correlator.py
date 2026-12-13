"""Network and API intelligence engine with action-to-network correlation."""

import json
import re
from typing import Any, Literal
from urllib.parse import parse_qs, urlparse

import networkx as nx

from core.domain.interaction import ActionRecord
from core.domain.models import EpistemicStatus
from core.domain.network import (
    ActionNetworkCorrelation,
    APIDependencyEdge,
    APIEndpoint,
    NetworkEvent,
    NetworkIntelligenceReport,
    WebSocketMessageRecord,
)
from core.network.schema_inferrer import (
    build_draft_openapi,
    infer_json_schema,
    merge_json_schemas,
    normalize_api_path,
)
from core.security.policy import SecurityPolicyEngine

_GQL_OP_RE = re.compile(
    r"\b(query|mutation|subscription)\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE
)
_STATIC_RESOURCE_TYPES = {"image", "font", "stylesheet", "media"}


def _try_parse_json(raw: Any) -> Any:
    if raw is None or isinstance(raw, (dict, list, int, float, bool)):
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            return json.loads(stripped)
        except ValueError:
            return raw[:500]
    return raw


class NetworkIntelligenceEngine:
    """Captures, redacts, correlates, and structures observable API/WebSocket behavior."""

    def __init__(self, policy_engine: SecurityPolicyEngine) -> None:
        self._policy = policy_engine
        self._events: list[NetworkEvent] = []
        self._ws_messages: list[WebSocketMessageRecord] = []

    def event_count(self) -> int:
        return len(self._events)

    def event_ids_since(self, index: int) -> list[str]:
        return [ev.event_id for ev in self._events[index:]]

    async def record_raw_http_event(self, raw: dict[str, Any]) -> NetworkEvent | None:
        """Validate, redact, and store a browser-observed HTTP request/response."""
        url = str(raw.get("url", ""))
        if not url or url.startswith(("data:", "blob:")):
            return None
        resource_type = str(raw.get("resource_type", "fetch"))
        if resource_type in _STATIC_RESOURCE_TYPES:
            return None

        parsed = urlparse(url)
        path = parsed.path or "/"
        norm_path = normalize_api_path(path)

        req_headers_clean, req_red = self._policy.redact_mapping(dict(raw.get("headers") or {}))
        resp_headers_clean, resp_red = self._policy.redact_mapping(
            dict(raw.get("response_headers") or {})
        )

        req_parsed = _try_parse_json(raw.get("post_data"))
        resp_parsed = _try_parse_json(raw.get("response_body"))

        body_red: list[str] = []
        if isinstance(req_parsed, dict):
            req_parsed, r1 = self._policy.redact_mapping(req_parsed)
            body_red.extend(r1)
        elif isinstance(req_parsed, str):
            req_parsed = self._policy.redact_text(req_parsed)

        if isinstance(resp_parsed, dict):
            resp_parsed, r2 = self._policy.redact_mapping(resp_parsed)
            body_red.extend(r2)
        elif isinstance(resp_parsed, str):
            resp_parsed = self._policy.redact_text(resp_parsed)

        is_gql = False
        gql_op: str | None = None
        if isinstance(req_parsed, dict) and (
            "query" in req_parsed or "operationName" in req_parsed
        ):
            is_gql = True
            if req_parsed.get("operationName"):
                gql_op = str(req_parsed["operationName"])
            elif isinstance(req_parsed.get("query"), str):
                match = _GQL_OP_RE.search(req_parsed["query"])
                if match:
                    gql_op = f"{match.group(1).lower()}:{match.group(2)}"

        event = NetworkEvent(
            method=str(raw.get("method", "GET")).upper(),
            url=url,
            path=path,
            normalized_path=norm_path,
            status_code=int(raw.get("status", 0)),
            resource_type=resource_type,
            content_type=str(raw.get("content_type", "")),
            request_headers=req_headers_clean,
            response_headers=resp_headers_clean,
            request_body=req_parsed,
            response_body=resp_parsed,
            redactions_applied=sorted(set(req_red + resp_red + body_red)),
            latency_ms=float(raw.get("latency_ms", 0.0)),
            is_graphql=is_gql,
            graphql_operation=gql_op,
        )
        self._events.append(event)
        return event

    def record_websocket_message(
        self, *, url: str, direction: str, payload: Any
    ) -> WebSocketMessageRecord:
        parsed = _try_parse_json(payload)
        if isinstance(parsed, dict):
            parsed, _ = self._policy.redact_mapping(parsed)
        elif isinstance(parsed, str):
            parsed = self._policy.redact_text(parsed)
        dir_lit: Literal["sent", "received"] = "sent" if direction == "sent" else "received"
        msg = WebSocketMessageRecord(url=url, direction=dir_lit, payload=parsed)
        self._ws_messages.append(msg)
        return msg

    def analyze(
        self,
        *,
        title: str,
        target_url: str,
        action_records: list[ActionRecord],
        inferred_endpoints: list[dict[str, Any]] | None = None,
    ) -> NetworkIntelligenceReport:
        """Synthesize endpoint inventory, correlations, dependency graph, and draft OpenAPI."""
        events_by_id = {ev.event_id: ev for ev in self._events}
        ep_map: dict[tuple[str, str], APIEndpoint] = {}

        # Filter to API-like traffic (xhr/fetch/json/graphql or non-GET)
        api_events = [
            ev
            for ev in self._events
            if ev.resource_type in {"fetch", "xhr"}
            or "json" in ev.content_type.lower()
            or ev.is_graphql
            or ev.method != "GET"
        ]

        for ev in api_events:
            key = (ev.method, ev.normalized_path)
            ep = ep_map.get(key)
            parsed_ev = urlparse(ev.url)
            origin = (
                f"{parsed_ev.scheme}://{parsed_ev.netloc}"
                if parsed_ev.scheme and parsed_ev.netloc
                else None
            )
            if ep is None:
                ep = APIEndpoint(
                    method=ev.method,
                    path_template=ev.normalized_path,
                    base_url=origin,
                    epistemic_status=EpistemicStatus.OBSERVED,
                )
                ep_map[key] = ep
            elif ep.base_url is None and origin is not None:
                ep.base_url = origin

            ep.observed_count += 1
            if parsed_ev.query:
                q_dict = parse_qs(parsed_ev.query)
                for qk, qvals in q_dict.items():
                    existing_vals = ep.query_params.setdefault(qk, [])
                    for qv in qvals:
                        if qv not in existing_vals:
                            existing_vals.append(qv)
                if not ep.request_schema:
                    ep.request_schema = infer_json_schema(
                        {k: (v[0] if len(v) == 1 else v) for k, v in q_dict.items()}
                    )
            if ev.status_code and ev.status_code not in ep.status_codes:
                ep.status_codes.append(ev.status_code)
            if ev.event_id not in ep.evidence_event_ids:
                ep.evidence_event_ids.append(ev.event_id)
            if ev.graphql_operation and ev.graphql_operation not in ep.graphql_operations:
                ep.graphql_operations.append(ev.graphql_operation)

            if ev.request_body is not None:
                req_schema = infer_json_schema(ev.request_body)
                ep.request_schema = merge_json_schemas(ep.request_schema, req_schema)
            if ev.response_body is not None and ev.status_code:
                code_str = str(ev.status_code)
                resp_schema = infer_json_schema(ev.response_body)
                existing_resp = ep.response_schemas.get(code_str, {})
                ep.response_schemas[code_str] = merge_json_schemas(existing_resp, resp_schema)

        # Action-to-network correlation
        correlations: list[ActionNetworkCorrelation] = []
        for act in action_records:
            linked_evs = [
                events_by_id[eid] for eid in act.related_network_events if eid in events_by_id
            ]
            sigs: list[str] = []
            for ev in linked_evs:
                sig = f"{ev.method} {ev.normalized_path}"
                if sig not in sigs:
                    sigs.append(sig)
                ep = ep_map.get((ev.method, ev.normalized_path))
                if ep is not None:
                    label = f"{act.action_type.value}:{act.element_identifier}"
                    if label not in ep.correlated_action_labels:
                        ep.correlated_action_labels.append(label)
            if linked_evs:
                correlations.append(
                    ActionNetworkCorrelation(
                        action_id=act.action_id,
                        action_type=act.action_type.value,
                        element_identifier=act.element_identifier,
                        input_value=act.input_value,
                        network_event_ids=[e.event_id for e in linked_evs],
                        endpoint_signatures=sigs,
                        state_changed=act.observable_changes.state_hash_changed,
                    )
                )

        # Merge inferred public JS bundle / HTML form endpoints if not already observed live
        for hint in inferred_endpoints or []:
            h_method = str(hint.get("method", "GET")).upper()
            h_path = str(hint.get("path_template", "")).strip()
            if not h_path:
                continue
            h_key = (h_method, h_path)
            if h_key not in ep_map:
                ep_map[h_key] = APIEndpoint(
                    method=h_method,
                    path_template=h_path,
                    base_url=hint.get("base_url"),
                    epistemic_status=EpistemicStatus.INFERRED,
                    observed_count=0,
                    request_schema=dict(hint.get("request_schema") or {}),
                    evidence_event_ids=[str(hint.get("evidence_ref", ""))]
                    if hint.get("evidence_ref")
                    else [],
                )
            else:
                req_s = dict(hint.get("request_schema") or {})
                if req_s and not ep_map[h_key].request_schema:
                    ep_map[h_key].request_schema = req_s

        endpoints = sorted(ep_map.values(), key=lambda e: (e.path_template, e.method))
        dependencies = self._infer_dependencies(api_events, endpoints)
        draft_openapi = build_draft_openapi(
            title=title,
            target_url=target_url,
            endpoints=endpoints,
        )

        return NetworkIntelligenceReport(
            events=list(self._events),
            websocket_messages=list(self._ws_messages),
            endpoints=endpoints,
            dependencies=dependencies,
            correlations=correlations,
            draft_openapi=draft_openapi,
        )

    @staticmethod
    def _infer_dependencies(
        events: list[NetworkEvent],
        endpoints: list[APIEndpoint],
    ) -> list[APIDependencyEdge]:
        graph = nx.DiGraph()
        edges: list[APIDependencyEdge] = []
        seen: set[tuple[str, str, str]] = set()

        # 1. Producer-consumer ID tracking (POST response contains `id` used in later path)
        produced_ids: dict[str, tuple[str, str]] = {}
        for ev in events:
            sig = f"{ev.method} {ev.normalized_path}"
            graph.add_node(sig)
            for val, (prod_sig, prod_ev_id) in list(produced_ids.items()):
                if val in ev.path and prod_sig != sig:
                    key = (prod_sig, sig, "produces_identifier")
                    if key not in seen:
                        seen.add(key)
                        edges.append(
                            APIDependencyEdge(
                                source_endpoint=prod_sig,
                                target_endpoint=sig,
                                relationship="produces_identifier",
                                shared_field="id",
                                epistemic_status=EpistemicStatus.INFERRED,
                                evidence_refs=[prod_ev_id, ev.event_id],
                            )
                        )
                        graph.add_edge(prod_sig, sig)

            if ev.method == "POST" and isinstance(ev.response_body, dict):
                for id_field in ("id", "item_id", "order_id", "cart_id", "booking_id"):
                    raw_id = ev.response_body.get(id_field)
                    if raw_id is not None and str(raw_id).strip():
                        produced_ids[str(raw_id)] = (sig, ev.event_id)

        # 2. Structural resource lifecycle heuristic (POST /res -> GET/PATCH/PUT/DELETE /res/{id})
        ep_sigs = {f"{e.method} {e.path_template}": e for e in endpoints}
        for sig, ep in ep_sigs.items():
            if ep.method == "POST":
                item_prefix = f"{ep.path_template.rstrip('/')}/{{id}}"
                for target_method in ("GET", "PATCH", "PUT", "DELETE"):
                    target_sig = f"{target_method} {item_prefix}"
                    if target_sig in ep_sigs:
                        key = (sig, target_sig, "state_precondition")
                        if key not in seen:
                            seen.add(key)
                            edges.append(
                                APIEndpointEdgeFactory.precondition(
                                    sig, target_sig, ep.evidence_event_ids[:2]
                                )
                            )
        return edges


class APIEndpointEdgeFactory:
    """Small helper constructing state precondition dependency edges."""

    @staticmethod
    def precondition(src: str, dst: str, refs: list[str]) -> APIDependencyEdge:
        return APIDependencyEdge(
            source_endpoint=src,
            target_endpoint=dst,
            relationship="state_precondition",
            shared_field=None,
            epistemic_status=EpistemicStatus.INFERRED,
            evidence_refs=refs,
        )
