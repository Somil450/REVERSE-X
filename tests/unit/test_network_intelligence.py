"""Unit tests for Stage 3 synthetic data and Stage 4 network/OpenAPI inference."""

from core.browser.synthetic_data import generate_synthetic_value
from core.domain.discovery import ControlKind, DiscoveredControl
from core.domain.interaction import ActionRecord, ActionType, ObservableDiff, StateSummary
from core.domain.models import EpistemicStatus, ScopePolicy
from core.network.correlator import NetworkIntelligenceEngine
from core.network.schema_inferrer import infer_json_schema, normalize_api_path
from core.security.policy import SecurityPolicyEngine


def test_synthetic_data_respects_control_bounds() -> None:
    slider = DiscoveredControl(
        control_id="s1",
        kind=ControlKind.SLIDER,
        tag="input",
        input_type="range",
        min_value=10,
        max_value=50,
        step_value=5,
        selector="#slider",
    )
    val = generate_synthetic_value(slider, variant=0)
    assert isinstance(val, (int, float))
    assert 10 <= float(val) <= 50

    email = DiscoveredControl(
        control_id="e1",
        kind=ControlKind.TEXT_INPUT,
        tag="input",
        input_type="email",
        selector="#email",
    )
    assert "@" in str(generate_synthetic_value(email))


def test_path_normalization_and_json_schema_inference() -> None:
    assert normalize_api_path("/api/items/42") == "/api/items/{id}"
    assert (
        normalize_api_path("/orders/550e8400-e29b-41d4-a716-446655440000/status")
        == "/orders/{id}/status"
    )
    schema = infer_json_schema({"id": 1, "active": True, "price": 19.5, "tags": ["a"]})
    assert schema["properties"]["id"]["type"] == "integer"
    assert schema["properties"]["active"]["type"] == "boolean"
    assert schema["properties"]["price"]["type"] == "number"


async def test_network_engine_correlates_actions_redacts_and_builds_openapi() -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True)
    )
    net = NetworkIntelligenceEngine(policy)

    ev1 = await net.record_raw_http_event(
        {
            "url": "http://127.0.0.1:9000/api/items",
            "method": "POST",
            "resource_type": "fetch",
            "headers": {"Authorization": "Bearer topsecret"},
            "post_data": '{"name":"Widget","qty":2}',
            "status": 201,
            "content_type": "application/json",
            "response_body": '{"id": 77, "name": "Widget", "qty": 2}',
        }
    )
    ev2 = await net.record_raw_http_event(
        {
            "url": "http://127.0.0.1:9000/api/items/77",
            "method": "GET",
            "resource_type": "fetch",
            "headers": {},
            "status": 200,
            "content_type": "application/json",
            "response_body": '{"id": 77, "name": "Widget", "qty": 2}',
        }
    )
    ev3 = await net.record_raw_http_event(
        {
            "url": "http://127.0.0.1:9000/graphql",
            "method": "POST",
            "resource_type": "fetch",
            "post_data": '{"query":"query GetStatus { status }","operationName":"GetStatus"}',
            "status": 200,
            "content_type": "application/json",
            "response_body": '{"data":{"status":"OK"}}',
        }
    )
    assert ev1 is not None and ev2 is not None and ev3 is not None
    assert ev1.request_headers["Authorization"] == "[REDACTED]"
    assert ev3.is_graphql and ev3.graphql_operation == "GetStatus"

    dummy_state = StateSummary(url="http://127.0.0.1:9000/", route_path="/", state_hash="s0")
    action = ActionRecord(
        action_id="act_1",
        element_identifier="#add-item",
        action_type=ActionType.SUBMIT_FORM,
        initial_state=dummy_state,
        resulting_state=dummy_state,
        related_network_events=[ev1.event_id],
        observable_changes=ObservableDiff(state_hash_changed=True),
    )

    report = net.analyze(
        title="Inventory", target_url="http://127.0.0.1:9000", action_records=[action]
    )
    assert len(report.endpoints) == 3
    assert all(ep.epistemic_status == EpistemicStatus.OBSERVED for ep in report.endpoints)
    assert any(
        d.relationship == "produces_identifier" and d.target_endpoint == "GET /api/items/{id}"
        for d in report.dependencies
    )
    assert len(report.correlations) == 1
    assert report.correlations[0].endpoint_signatures == ["POST /api/items"]
    assert report.draft_openapi["openapi"] == "3.1.0"
    assert "/api/items/{id}" in report.draft_openapi["paths"]


async def test_arbitrary_url_origin_query_and_nested_db_entity_inference() -> None:
    from core.behavior.inference_engine import BehavioralInferenceEngine
    from core.discovery.crawler import _is_same_site
    from core.evidence.store import EvidenceStore

    assert _is_same_site("https://app.example.com/home", "https://api.example.com/v1") is True
    assert _is_same_site("https://app.example.com/home", "https://twitter.com/share") is False

    policy = SecurityPolicyEngine(ScopePolicy(allow_local_benchmark=True))
    net = NetworkIntelligenceEngine(policy)
    await net.record_raw_http_event(
        {
            "url": "http://127.0.0.1:8000/api/orders?status=open&page=1",
            "method": "GET",
            "resource_type": "fetch",
            "status": 200,
            "content_type": "application/json",
            "response_body": (
                '{"items": [{"id": 1, "customer": "A", "line_items": [{"sku": "S1", "qty": 2}]}]}'
            ),
        }
    )
    await net.record_raw_http_event(
        {
            "url": "http://127.0.0.1:8000/api/categories",
            "method": "GET",
            "resource_type": "xhr",
            "status": 200,
            "content_type": "application/json",
            "response_body": '[{"id": 5, "name": "Electronics"}]',
        }
    )
    rep = net.analyze(title="SPA", target_url="http://127.0.0.1:5173", action_records=[])
    orders_ep = next(ep for ep in rep.endpoints if ep.path_template == "/api/orders")
    assert orders_ep.base_url == "http://127.0.0.1:8000"
    assert orders_ep.query_params == {"status": ["open"], "page": ["1"]}

    ir = BehavioralInferenceEngine(EvidenceStore()).build_ir(
        project_id="p_spa",
        job_id="j_spa",
        target_url="http://127.0.0.1:5173",
        actions=[],
        network_report=rep,
    )
    by_name = {e.name: {f.name: f.field_type for f in e.fields} for e in ir.entities}
    assert "Order" in by_name and "customer" in by_name["Order"]
    assert "Line_item" in by_name and "order_id" in by_name["Line_item"]
    assert "Category" in by_name and "name" in by_name["Category"]
