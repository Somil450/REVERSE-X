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


def _entity_name_from_path(path_template: str) -> str:
    parts = [
        p
        for p in path_template.split("/")
        if p and not p.startswith("{") and p not in {"api", "v1", "v2"}
    ]
    if not parts:
        return "Resource"
    word = parts[-1].rstrip("s") or parts[-1]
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

        # Infer entities and validation/status rules from endpoints
        entities = self._infer_entities(network_report.endpoints, ev_by_net_id)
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
        endpoints: list[APIEndpoint], ev_by_net_id: dict[str, str]
    ) -> list[IREntity]:
        by_name: dict[str, IREntity] = {}
        for ep in endpoints:
            if ep.method not in {"POST", "GET", "PUT", "PATCH"}:
                continue
            name = _entity_name_from_path(ep.path_template)
            resp_schema = next(iter(ep.response_schemas.values()), {})
            fields = _schema_to_fields(resp_schema or ep.request_schema)
            if not fields:
                continue
            refs = [ev_by_net_id[eid] for eid in ep.evidence_event_ids if eid in ev_by_net_id]
            if name not in by_name:
                by_name[name] = IREntity(
                    name=name,
                    fields=fields,
                    epistemic_status=EpistemicStatus.INFERRED,
                    evidence_refs=refs,
                )
            else:
                existing_names = {f.name for f in by_name[name].fields}
                for f in fields:
                    if f.name not in existing_names:
                        by_name[name].fields.append(f)
                        existing_names.add(f.name)
                by_name[name].evidence_refs = sorted(set(by_name[name].evidence_refs + refs))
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
