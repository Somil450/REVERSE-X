"""Builds an evidence-backed unified multi-layer application relationship graph."""

from urllib.parse import urlparse

from core.domain.behavior import BehavioralIR
from core.domain.discovery import (
    ApplicationGraphEdge,
    ApplicationGraphNode,
    ApplicationRelationshipGraph,
    DiscoveryResult,
)
from core.domain.interaction import ActionRecord
from core.domain.network import NetworkIntelligenceReport


def build_application_relationship_graph(
    *,
    target_url: str,
    discovery: DiscoveryResult | None = None,
    actions: list[ActionRecord] | None = None,
    network_report: NetworkIntelligenceReport | None = None,
    behavioral_ir: BehavioralIR | None = None,
) -> ApplicationRelationshipGraph:
    """Assemble domains, pages, routes, UI components, APIs, schemas, states, rules, DB, deps."""
    nodes: dict[str, ApplicationGraphNode] = {}
    edges: dict[str, ApplicationGraphEdge] = {}

    def add_node(node: ApplicationGraphNode) -> None:
        if node.node_id not in nodes:
            nodes[node.node_id] = node

    def add_edge(
        source_id: str,
        target_id: str,
        relationship: str,
        *,
        epistemic_status: str = "observed",
        evidence_refs: list[str] | None = None,
    ) -> None:
        eid = f"e::{source_id}->{relationship}->{target_id}"
        if eid not in edges and source_id in nodes and target_id in nodes:
            edges[eid] = ApplicationGraphEdge(
                edge_id=eid,
                source_id=source_id,
                target_id=target_id,
                relationship=relationship,
                epistemic_status=epistemic_status,  # type: ignore[arg-type]
                evidence_refs=list(evidence_refs or []),
            )

    parsed_root = urlparse(target_url)
    root_host = (parsed_root.hostname or "target").lower()
    root_domain_id = f"domain::{root_host}"
    add_node(
        ApplicationGraphNode(
            node_id=root_domain_id,
            node_type="domain",
            label=root_host,
            epistemic_status="observed",
            evidence_refs=[f"seed://{target_url}"],
            metadata={"origin": f"{parsed_root.scheme}://{parsed_root.netloc}"},
        )
    )

    # 1. Domains, subdomains & external dependencies
    if discovery is not None:
        for orig in discovery.discovered_origins:
            host = orig.host
            is_ext = orig.category in {
                "external_dependency",
                "cdn",
                "analytics_service",
                "unknown_origin",
            }
            is_sub = host != root_host and host.endswith(f".{'.'.join(root_host.split('.')[-2:])}")
            nid = f"origin::{orig.origin}"
            ntype = (
                "external_dependency"
                if (is_ext and not orig.authorized)
                else (
                    "subdomain"
                    if is_sub
                    else ("domain" if host == root_host else "external_dependency")
                )
            )
            add_node(
                ApplicationGraphNode(
                    node_id=root_domain_id
                    if host == root_host and parsed_root.netloc == host
                    else nid,
                    node_type=ntype,  # type: ignore[arg-type]
                    label=f"{orig.host} ({orig.category})",
                    epistemic_status="observed",
                    evidence_refs=orig.sample_urls[:3],
                    metadata={
                        "origin": orig.origin,
                        "authorized": orig.authorized,
                        "approval_status": orig.approval_status,
                        "category": orig.category,
                        "relationship": orig.relationship,
                        "requests": orig.request_count,
                    },
                )
            )
            target_nid = root_domain_id if host == root_host and parsed_root.netloc == host else nid
            if target_nid != root_domain_id:
                add_edge(
                    root_domain_id,
                    target_nid,
                    orig.relationship,
                    epistemic_status="observed",
                    evidence_refs=orig.sample_urls[:2],
                )

        # 2. Pages, routes, UI components (capped per page for readable rendering)
        for snap in discovery.pages[:80]:
            page_id = f"page::{snap.state_hash}"
            route_id = f"route::{snap.route_path}"
            page_host = (urlparse(snap.url).hostname or root_host).lower()
            host_origin = f"{urlparse(snap.url).scheme}://{urlparse(snap.url).netloc}".lower()
            owner_id = (
                f"origin::{host_origin}"
                if f"origin::{host_origin}" in nodes
                else (root_domain_id if page_host == root_host else root_domain_id)
            )
            add_node(
                ApplicationGraphNode(
                    node_id=page_id,
                    node_type="page",
                    label=f"{snap.title or snap.route_path}",
                    epistemic_status="observed",
                    evidence_refs=[snap.snapshot_id],
                    metadata={"url": snap.url, "http_status": snap.http_status},
                )
            )
            add_node(
                ApplicationGraphNode(
                    node_id=route_id,
                    node_type="route",
                    label=snap.route_path,
                    epistemic_status="observed",
                    evidence_refs=[snap.snapshot_id],
                    metadata={"url": snap.url},
                )
            )
            add_edge(owner_id, page_id, "hosts", evidence_refs=[snap.snapshot_id])
            add_edge(page_id, route_id, "serves_route", evidence_refs=[snap.snapshot_id])

            for ctrl in [c for c in snap.controls if c.visible][:10]:
                cid = f"ui::{snap.state_hash}::{ctrl.control_id}"
                add_node(
                    ApplicationGraphNode(
                        node_id=cid,
                        node_type="ui_component",
                        label=f"[{ctrl.kind.value}] {ctrl.name or ctrl.text or ctrl.selector}",
                        epistemic_status="observed",
                        evidence_refs=[snap.snapshot_id],
                        metadata={"selector": ctrl.selector, "kind": ctrl.kind.value},
                    )
                )
                add_edge(page_id, cid, "renders", evidence_refs=[snap.snapshot_id])

        for ge in discovery.edges[:100]:
            add_edge(
                f"page::{ge.source_hash}",
                f"page::{ge.target_hash}",
                ge.edge_kind,
                epistemic_status="observed",
                evidence_refs=[ge.source_url, ge.target_url],
            )

    # 3. User actions -> API correlation
    for act in (actions or [])[:60]:
        aid = f"action::{act.action_id}"
        add_node(
            ApplicationGraphNode(
                node_id=aid,
                node_type="user_action",
                label=f"{act.action_type.value}: {act.element_identifier}",
                epistemic_status="observed",
                evidence_refs=act.evidence_refs,
                metadata={"outcome": act.execution_outcome},
            )
        )
        src_page = f"page::{act.initial_state.state_hash}"
        if src_page in nodes:
            add_edge(src_page, aid, "triggers_action", evidence_refs=act.evidence_refs)

    # 4. API endpoints, request schemas, response schemas
    if network_report is not None:
        for ep in network_report.endpoints[:60]:
            ep_id = f"api::{ep.endpoint_id}"
            ev_refs = list(ep.evidence_event_ids[:4])
            add_node(
                ApplicationGraphNode(
                    node_id=ep_id,
                    node_type="api_endpoint",
                    label=f"{ep.method} {ep.path_template}",
                    epistemic_status=ep.epistemic_status.value,
                    evidence_refs=ev_refs,
                    metadata={"base_url": ep.base_url, "status_codes": ep.status_codes},
                )
            )
            parent_id = root_domain_id
            if ep.base_url:
                cand_orig = f"origin::{ep.base_url.lower()}"
                if cand_orig in nodes:
                    parent_id = cand_orig
            add_edge(
                parent_id,
                ep_id,
                "exposes_api",
                epistemic_status=ep.epistemic_status.value,
                evidence_refs=ev_refs,
            )

            if ep.request_schema and ep.request_schema.get("properties"):
                req_id = f"req_schema::{ep.endpoint_id}"
                add_node(
                    ApplicationGraphNode(
                        node_id=req_id,
                        node_type="request_schema",
                        label=f"Req: {', '.join(list(ep.request_schema['properties'].keys())[:4])}",
                        epistemic_status="observed",
                        evidence_refs=ev_refs,
                        metadata=ep.request_schema,
                    )
                )
                add_edge(ep_id, req_id, "accepts_schema", evidence_refs=ev_refs)

            first_resp = next(iter(ep.response_schemas.values()), None)
            if first_resp and first_resp.get("properties"):
                res_id = f"resp_schema::{ep.endpoint_id}"
                resp_keys = ", ".join(list(first_resp["properties"].keys())[:4])
                add_node(
                    ApplicationGraphNode(
                        node_id=res_id,
                        node_type="response_schema",
                        label=f"Resp: {resp_keys}",
                        epistemic_status="observed",
                        evidence_refs=ev_refs,
                        metadata=first_resp,
                    )
                )
                add_edge(ep_id, res_id, "returns_schema", evidence_refs=ev_refs)

    # 5. Application states, transitions, business rules, and DB entities
    if behavioral_ir is not None:
        for st in behavioral_ir.states[:60]:
            sid = f"state::{st.state_id}"
            add_node(
                ApplicationGraphNode(
                    node_id=sid,
                    node_type="app_state",
                    label=f"State: {st.label or st.route_path}",
                    epistemic_status=st.epistemic_status.value,
                    evidence_refs=st.evidence_refs,
                )
            )
            if f"page::{st.state_id}" in nodes:
                add_edge(
                    f"page::{st.state_id}",
                    sid,
                    "exhibits_state",
                    epistemic_status=st.epistemic_status.value,
                    evidence_refs=st.evidence_refs,
                )

        for tr in behavioral_ir.transitions[:80]:
            tid = f"transition::{tr.transition_id}"
            add_node(
                ApplicationGraphNode(
                    node_id=tid,
                    node_type="state_transition",
                    label=tr.trigger_action,
                    epistemic_status=tr.epistemic_status.value,
                    evidence_refs=tr.evidence_refs,
                    metadata={"endpoint": tr.endpoint_signature},
                )
            )
            add_edge(
                f"state::{tr.source_state}",
                tid,
                "initiates",
                epistemic_status=tr.epistemic_status.value,
                evidence_refs=tr.evidence_refs,
            )
            add_edge(
                tid,
                f"state::{tr.target_state}",
                "leads_to",
                epistemic_status=tr.epistemic_status.value,
                evidence_refs=tr.evidence_refs,
            )

        for rule in behavioral_ir.rules[:40]:
            rid = f"rule::{rule.rule_id}"
            add_node(
                ApplicationGraphNode(
                    node_id=rid,
                    node_type="business_rule",
                    label=f"{rule.name} [{rule.category}]",
                    epistemic_status=rule.epistemic_status.value,
                    evidence_refs=rule.evidence_refs,
                    metadata={"predicate": rule.predicate_expr},
                )
            )
            if rule.target_endpoint and network_report is not None:
                for ep in network_report.endpoints:
                    if f"{ep.method} {ep.path_template}" == rule.target_endpoint:
                        add_edge(
                            f"api::{ep.endpoint_id}",
                            rid,
                            "enforces_rule",
                            epistemic_status=rule.epistemic_status.value,
                            evidence_refs=rule.evidence_refs,
                        )

        for ent in behavioral_ir.entities[:30]:
            eid = f"db::{ent.entity_id}"
            add_node(
                ApplicationGraphNode(
                    node_id=eid,
                    node_type="db_entity",
                    label=f"Table: {ent.name} ({len(ent.fields)} cols)",
                    epistemic_status=ent.epistemic_status.value,
                    evidence_refs=ent.evidence_refs,
                )
            )
            for rule in behavioral_ir.rules[:20]:
                add_edge(
                    f"rule::{rule.rule_id}",
                    eid,
                    "governs_entity",
                    epistemic_status="inferred",
                    evidence_refs=ent.evidence_refs or rule.evidence_refs,
                )

    return ApplicationRelationshipGraph(
        target_url=target_url,
        nodes=list(nodes.values()),
        edges=list(edges.values()),
    )
