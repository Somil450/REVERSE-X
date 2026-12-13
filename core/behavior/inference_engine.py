"""Behavioral inference engine combining AALpy automata learning and EFSM rule synthesis."""

from collections import defaultdict
from typing import Any, Literal

from aalpy.learning_algs import run_RPNI

from core.behavior.normalizer import normalize_dynamic_values
from core.domain.behavior import (
    BehavioralIR,
    IRDependency,
    IREntity,
    IRField,
    IRRule,
    IRState,
    IRTransition,
    IRUnknown,
)
from core.domain.discovery import ControlKind, DiscoveryResult
from core.domain.evidence import EvidenceKind
from core.domain.interaction import ActionRecord
from core.domain.models import EpistemicStatus
from core.domain.network import APIEndpoint, NetworkEvent, NetworkIntelligenceReport
from core.evidence.store import EvidenceStore


def _schema_to_fields(schema: dict[str, Any]) -> list[IRField]:
    props = schema.get("properties", {})
    req = set(schema.get("required", []))
    fields: list[IRField] = []
    for name, meta in props.items():
        raw_t = meta.get("type", "unknown")
        if isinstance(raw_t, list):
            raw_t = raw_t[0] if raw_t else "unknown"
        ftype: Literal["string", "integer", "number", "boolean", "array", "object", "unknown"] = (
            raw_t
            if raw_t in {"string", "integer", "number", "boolean", "array", "object"}
            else "unknown"
        )
        fields.append(IRField(name=name, field_type=ftype, required=name in req))
    return fields


def _extract_record_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Unwrap top-level JSON arrays and pagination wrappers into entity record schema."""
    if not isinstance(schema, dict):
        return {}
    if schema.get("type") == "array":
        items = schema.get("items", {})
        return _extract_record_schema(items) if isinstance(items, dict) else {}
    props = schema.get("properties")
    if not isinstance(props, dict):
        return {}
    for wrap_key in ("items", "data", "results", "records", "rows", "entries"):
        sub = props.get(wrap_key)
        if isinstance(sub, dict):
            if sub.get("type") == "array" and isinstance(sub.get("items"), dict):
                inner = _extract_record_schema(sub["items"])
                if inner.get("properties"):
                    return inner
            elif sub.get("type") == "object" and isinstance(sub.get("properties"), dict):
                return sub
    return schema


def _entity_name_from_path(path_template: str) -> str:
    parts = [
        p
        for p in path_template.split("/")
        if p and not p.startswith("{") and p not in {"api", "v1", "v2"}
    ]
    if not parts:
        return "Resource"
    word = parts[-1]
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 4 and word.endswith(("classes", "statuses", "addresses")):
        word = word[:-2]
    elif len(word) > 2 and word.endswith("s") and not word.endswith("ss"):
        word = word.rstrip("s") or word
    return word.capitalize()


class BehavioralInferenceEngine:
    """Constructs an evidence-backed Behavioral IR from traces, network events, and AALpy."""

    def __init__(self, evidence_store: EvidenceStore) -> None:
        self._evidence = evidence_store

    def build_ir(
        self,
        *,
        project_id: str,
        job_id: str,
        target_url: str,
        actions: list[ActionRecord],
        network_report: NetworkIntelligenceReport,
        discovery: DiscoveryResult | None = None,
    ) -> BehavioralIR:
        """Infer states, transitions, entities, validation rules, and AALpy automaton."""
        ev_by_net_id: dict[str, str] = {}
        for ev in network_report.events:
            rec = self._evidence.record(
                job_id=job_id,
                kind=EvidenceKind.NETWORK_EVENT,
                epistemic_status=EpistemicStatus.OBSERVED,
                source_ref=f"network://{ev.method}{ev.path}",
                data=ev.model_dump(mode="json"),
            )
            ev_by_net_id[ev.event_id] = rec.evidence_id

        states_map: dict[str, IRState] = {}
        transition_buckets: dict[tuple[str, str, str], list[tuple[ActionRecord, str]]] = (
            defaultdict(list)
        )
        rpni_traces: list[tuple[tuple[str, ...], str]] = []
        current_seq: list[str] = []

        for act in actions:
            act_ev = self._evidence.record(
                job_id=job_id,
                kind=EvidenceKind.USER_ACTION,
                epistemic_status=EpistemicStatus.OBSERVED,
                source_ref=f"action://{act.action_id}",
                data=act.model_dump(mode="json"),
            )
            init_h = act.initial_state.state_hash
            if init_h not in states_map:
                states_map[init_h] = IRState(
                    state_id=init_h,
                    label=act.initial_state.title or act.initial_state.route_path,
                    route_path=act.initial_state.route_path,
                    is_initial=(len(states_map) == 0),
                    epistemic_status=EpistemicStatus.OBSERVED,
                    evidence_refs=[act_ev.evidence_id],
                )

            if act.resulting_state is not None:
                res_h = act.resulting_state.state_hash
                if res_h not in states_map:
                    states_map[res_h] = IRState(
                        state_id=res_h,
                        label=act.resulting_state.title or act.resulting_state.route_path,
                        route_path=act.resulting_state.route_path,
                        is_initial=False,
                        epistemic_status=EpistemicStatus.OBSERVED,
                        evidence_refs=[act_ev.evidence_id],
                    )
                trigger = f"{act.action_type.value}:{act.element_identifier}"
                transition_buckets[(init_h, res_h, trigger)].append((act, act_ev.evidence_id))
                current_seq.append(trigger)
                norm_out = str(normalize_dynamic_values(act.resulting_state.route_path))
                rpni_traces.append((tuple(current_seq), norm_out))

        # Build EFSM transitions with stochastic tracking
        transitions: list[IRTransition] = []
        unknowns: list[IRUnknown] = []
        ep_by_sig = {f"{e.method} {e.path_template}": e for e in network_report.endpoints}
        net_by_id = {e.event_id: e for e in network_report.events}

        for (src_h, dst_h, trigger), items in transition_buckets.items():
            refs = [ev_id for _, ev_id in items]
            linked_ep_sig: str | None = None
            postconditions: list[str] = []
            distinct_outputs: set[str] = set()

            for act, _ in items:
                if act.resulting_state:
                    distinct_outputs.add(
                        str(normalize_dynamic_values(act.resulting_state.text_excerpt))
                    )
                for nid in act.related_network_events:
                    if nid in ev_by_net_id:
                        refs.append(ev_by_net_id[nid])
                    nev = net_by_id.get(nid)
                    if nev is not None:
                        linked_ep_sig = f"{nev.method} {nev.normalized_path}"
                        postconditions.append(f"HTTP {nev.status_code} from {linked_ep_sig}")

            ep_obj = ep_by_sig.get(linked_ep_sig) if linked_ep_sig else None
            transitions.append(
                IRTransition(
                    source_state=src_h,
                    target_state=dst_h,
                    trigger_action=trigger,
                    endpoint_signature=linked_ep_sig,
                    inputs=_schema_to_fields(ep_obj.request_schema) if ep_obj else [],
                    outputs=(
                        _schema_to_fields(next(iter(ep_obj.response_schemas.values()), {}))
                        if ep_obj
                        else []
                    ),
                    postconditions=sorted(set(postconditions)),
                    observed_count=len(items),
                    stochastic_variants=max(1, len(distinct_outputs)),
                    epistemic_status=EpistemicStatus.OBSERVED,
                    evidence_refs=sorted(set(refs)),
                )
            )
            if len(distinct_outputs) > 1 and len(items) > 1:
                unknowns.append(
                    IRUnknown(
                        area=trigger,
                        description=(
                            f"Action '{trigger}' produced {len(distinct_outputs)} distinct "
                            "normalized outputs from the same control state hash."
                        ),
                        reason="stochastic_variance",
                        evidence_refs=sorted(set(refs)),
                    )
                )

        # Merge discovered page states & transitions when DiscoveryResult is provided
        if discovery is not None:
            for snap in discovery.pages:
                if snap.state_hash not in states_map:
                    states_map[snap.state_hash] = IRState(
                        state_id=snap.state_hash,
                        label=snap.title or snap.route_path,
                        route_path=snap.route_path,
                        is_initial=(len(states_map) == 0),
                        epistemic_status=EpistemicStatus.OBSERVED,
                        evidence_refs=[snap.snapshot_id],
                    )
            for gedge in discovery.edges:
                tkey = (
                    gedge.source_hash,
                    gedge.target_hash,
                    gedge.trigger_label or gedge.edge_kind,
                )
                if (
                    gedge.source_hash in states_map
                    and gedge.target_hash in states_map
                    and not any(
                        t.source_state == tkey[0] and t.target_state == tkey[1] for t in transitions
                    )
                ):
                    transitions.append(
                        IRTransition(
                            source_state=gedge.source_hash,
                            target_state=gedge.target_hash,
                            trigger_action=gedge.trigger_label or gedge.edge_kind,
                            epistemic_status=EpistemicStatus.OBSERVED,
                            evidence_refs=[gedge.source_url, gedge.target_url],
                        )
                    )

        # Learn a passive Mealy machine via AALpy RPNI when sufficient trace data exists
        aalpy_dot: str | None = None
        if len(rpni_traces) >= 2:
            try:
                learned_mealy = run_RPNI(
                    rpni_traces,
                    automaton_type="mealy",
                    print_info=False,
                )
                if learned_mealy is not None:
                    aalpy_dot = str(learned_mealy)
            except Exception:
                aalpy_dot = None

        # Infer entities and validation/status rules from endpoints, forms, SSR payloads & sections
        entities = self._infer_entities(network_report.endpoints, ev_by_net_id, discovery=discovery)
        rules = self._infer_baseline_rules(
            network_report.events, network_report.endpoints, ev_by_net_id
        )
        dependencies = [
            IRDependency(
                source_id=d.source_endpoint,
                target_id=d.target_endpoint,
                kind=(
                    "produces_id" if d.relationship == "produces_identifier" else "requires_state"
                ),
                description=f"Shared field: {d.shared_field or 'resource_state'}",
                evidence_refs=[ev_by_net_id[r] for r in d.evidence_refs if r in ev_by_net_id],
            )
            for d in network_report.dependencies
        ]

        return BehavioralIR(
            project_id=project_id,
            job_id=job_id,
            target_url=target_url,
            states=list(states_map.values()),
            transitions=transitions,
            entities=entities,
            rules=rules,
            dependencies=dependencies,
            unknowns=unknowns,
            aalpy_dot=aalpy_dot,
            metadata={
                "observed_endpoints": len(network_report.endpoints),
                "total_actions": len(actions),
            },
        )

    @staticmethod
    def _infer_entities(
        endpoints: list[APIEndpoint],
        ev_by_net_id: dict[str, str],
        *,
        discovery: DiscoveryResult | None = None,
    ) -> list[IREntity]:
        by_name: dict[str, IREntity] = {}

        def _merge_entity(ent_name: str, fields: list[IRField], refs: list[str]) -> None:
            if not fields:
                return
            if ent_name not in by_name:
                by_name[ent_name] = IREntity(
                    name=ent_name,
                    fields=fields,
                    epistemic_status=EpistemicStatus.INFERRED,
                    evidence_refs=refs,
                )
            else:
                existing_names = {f.name for f in by_name[ent_name].fields}
                for fld in fields:
                    if fld.name not in existing_names:
                        by_name[ent_name].fields.append(fld)
                        existing_names.add(fld.name)
                by_name[ent_name].evidence_refs = sorted(
                    set(by_name[ent_name].evidence_refs + refs)
                )

        for ep in endpoints:
            if ep.method not in {"POST", "GET", "PUT", "PATCH"}:
                continue
            name = _entity_name_from_path(ep.path_template)
            resp_raw = next(iter(ep.response_schemas.values()), {})
            resp_rec = _extract_record_schema(resp_raw)
            req_rec = _extract_record_schema(ep.request_schema)

            resp_fields = _schema_to_fields(resp_rec)
            req_fields = _schema_to_fields(req_rec)
            # Merge response record fields, request fields, and query parameters cleanly
            merged_fields: list[IRField] = list(resp_fields)
            seen_f = {f.name for f in merged_fields}
            for rf in req_fields:
                if rf.name not in seen_f:
                    merged_fields.append(rf)
                    seen_f.add(rf.name)
            for qk in ep.query_params:
                if qk not in seen_f:
                    merged_fields.append(IRField(name=qk, field_type="string", required=False))
                    seen_f.add(qk)

            if not merged_fields:
                continue
            refs = [ev_by_net_id[eid] for eid in ep.evidence_event_ids if eid in ev_by_net_id]
            _merge_entity(name, merged_fields, refs)

            # Infer normalized child sub-entities for nested arrays of objects (e.g. line_items)
            for fname, fmeta in (resp_rec.get("properties") or {}).items():
                if isinstance(fmeta, dict) and fmeta.get("type") == "array":
                    child_obj = fmeta.get("items", {})
                    if isinstance(child_obj, dict) and isinstance(
                        child_obj.get("properties"), dict
                    ):
                        child_name = _entity_name_from_path(f"/{fname}")
                        if child_name == name:
                            child_name = f"{name}Item"
                        child_fields = _schema_to_fields(child_obj)
                        fk_name = f"{name.lower()}_id"
                        if child_fields and not any(cf.name == fk_name for cf in child_fields):
                            child_fields.insert(
                                0, IRField(name=fk_name, field_type="integer", required=True)
                            )
                        _merge_entity(child_name, child_fields, refs)

        if discovery is not None:
            for page in discovery.pages:
                controls_by_id = {c.control_id: c for c in page.controls}
                # Form-driven entity inference
                for form in page.forms:
                    f_fields: list[IRField] = []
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
                        clean = "".join(
                            ch if ch.isalnum() or ch == "_" else "_" for ch in fname.strip()
                        ).strip("_")
                        if not clean:
                            continue
                        it = (ctrl.input_type or "").lower()
                        ftype: Literal[
                            "string", "integer", "number", "boolean", "array", "object", "unknown"
                        ] = (
                            "boolean"
                            if ctrl.kind in {ControlKind.CHECKBOX, ControlKind.SWITCH}
                            else (
                                "number"
                                if ctrl.kind == ControlKind.SLIDER or it in {"number", "range"}
                                else ("integer" if it == "integer" else "string")
                            )
                        )
                        f_fields.append(IRField(name=clean, field_type=ftype, required=False))
                    if f_fields:
                        ent_n = _entity_name_from_path(form.action or page.route_path or "/form")
                        _merge_entity(ent_n, f_fields, [page.snapshot_id])

                # SSR JSON-LD / __NEXT_DATA__ entity inference
                for sp in page.structured_payloads:
                    if not isinstance(sp, dict) or sp.get("source") not in {"json_ld", "next_data"}:
                        continue
                    data = sp.get("data")
                    if isinstance(data, dict):
                        raw_type = str(data.get("@type") or "").strip()
                        ent_n = raw_type.capitalize() if raw_type.isalpha() else ""
                        if not ent_n:
                            for k, v in data.items():
                                if isinstance(v, list) and v and isinstance(v[0], dict):
                                    ent_n = _entity_name_from_path(f"/{k}")
                                    data = v[0]
                                    break
                        if ent_n:
                            s_fields: list[IRField] = []
                            for k, v in list(data.items())[:12]:
                                if str(k).startswith("@"):
                                    continue
                                ft: Literal[
                                    "string",
                                    "integer",
                                    "number",
                                    "boolean",
                                    "array",
                                    "object",
                                    "unknown",
                                ] = (
                                    "boolean"
                                    if isinstance(v, bool)
                                    else (
                                        "integer"
                                        if isinstance(v, int)
                                        else (
                                            "number"
                                            if isinstance(v, float)
                                            else (
                                                "array"
                                                if isinstance(v, list)
                                                else ("object" if isinstance(v, dict) else "string")
                                            )
                                        )
                                    )
                                )
                                s_fields.append(IRField(name=str(k), field_type=ft, required=False))
                            _merge_entity(ent_n, s_fields, [page.snapshot_id])

            # Content/route collection entity fallback when website has rich UI sections/routes
            if not by_name and discovery.pages:
                content_fields = [
                    IRField(name="title", field_type="string", required=True),
                    IRField(name="route_path", field_type="string", required=True),
                    IRField(name="summary", field_type="string", required=False),
                    IRField(name="href", field_type="string", required=False),
                ]
                _merge_entity(
                    "CatalogItem",
                    content_fields,
                    [p.snapshot_id for p in discovery.pages[:5]],
                )

        return list(by_name.values())

    @staticmethod
    def _infer_baseline_rules(
        events: list[NetworkEvent],
        endpoints: list[APIEndpoint],
        ev_by_net_id: dict[str, str],
    ) -> list[IRRule]:
        rules: list[IRRule] = []
        for ep in endpoints:
            refs = [ev_by_net_id[eid] for eid in ep.evidence_event_ids if eid in ev_by_net_id]
            req_fields = ep.request_schema.get("required", [])
            if req_fields:
                rules.append(
                    IRRule(
                        name=f"Required fields on {ep.method} {ep.path_template}",
                        category="validation",
                        description=f"Observed required payload fields: {', '.join(req_fields)}",
                        predicate_expr=" and ".join(f"'{f}' in payload" for f in req_fields),
                        target_endpoint=f"{ep.method} {ep.path_template}",
                        epistemic_status=EpistemicStatus.INFERRED,
                        confidence_basis=f"observed_in_{ep.observed_count}_requests",
                        evidence_refs=refs,
                    )
                )
            if any(code in {400, 409, 422} for code in ep.status_codes):
                err_evs = [
                    ev_by_net_id[e.event_id]
                    for e in events
                    if e.method == ep.method
                    and e.normalized_path == ep.path_template
                    and e.status_code in {400, 409, 422}
                    and e.event_id in ev_by_net_id
                ]
                rules.append(
                    IRRule(
                        name=f"Input/State rejection on {ep.method} {ep.path_template}",
                        category="state_guard",
                        description="Endpoint rejects invalid input or state transitions with 4xx",
                        predicate_expr="validation_or_state_guard_enforced",
                        target_endpoint=f"{ep.method} {ep.path_template}",
                        epistemic_status=EpistemicStatus.OBSERVED,
                        confidence_basis="observed_4xx_response",
                        evidence_refs=err_evs or refs,
                    )
                )
        return rules
