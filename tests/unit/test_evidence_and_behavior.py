"""Unit tests for Stage 5 EvidenceStore, dynamic normalizer, and BehavioralIR inference."""

from core.behavior.inference_engine import BehavioralInferenceEngine
from core.behavior.normalizer import normalize_dynamic_values
from core.domain.evidence import EvidenceKind
from core.domain.interaction import ActionRecord, ActionType, ObservableDiff, StateSummary
from core.domain.models import EpistemicStatus, ScopePolicy
from core.evidence.store import EvidenceStore
from core.network.correlator import NetworkIntelligenceEngine
from core.security.policy import SecurityPolicyEngine


def test_evidence_store_hashes_and_redacts() -> None:
    store = EvidenceStore()
    rec = store.record(
        job_id="job_1",
        kind=EvidenceKind.NETWORK_EVENT,
        epistemic_status=EpistemicStatus.OBSERVED,
        source_ref="network://POST/login",
        data={"password": "my_secret_password", "user": "alice"},
    )
    assert rec.payload_hash.startswith("sha256:")
    assert rec.data["password"] == "[REDACTED]"
    assert "password" in rec.redactions_applied
    assert store.get(rec.evidence_id) == rec
    assert len(store.list_by_job("job_1", kind=EvidenceKind.NETWORK_EVENT)) == 1


def test_dynamic_value_normalizer() -> None:
    raw = {
        "id": "550e8400-e29b-41d4-a716-446655440000",
        "created_at": "2026-12-06T09:15:00Z",
        "timestamp": 1733476500,
        "total": 45.0,
    }
    norm = normalize_dynamic_values(raw)
    assert norm["id"] == "<UUID>"
    assert norm["created_at"] == "<DYNAMIC:created_at>"
    assert norm["timestamp"] == "<DYNAMIC:timestamp>"
    assert norm["total"] == 45.0


async def test_behavioral_inference_builds_efsm_entities_and_aalpy_model() -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True)
    )
    net = NetworkIntelligenceEngine(policy)
    ev1 = await net.record_raw_http_event(
        {
            "url": "http://127.0.0.1:9000/api/carts",
            "method": "POST",
            "resource_type": "fetch",
            "post_data": '{"item":"Book","qty":2}',
            "status": 201,
            "content_type": "application/json",
            "response_body": '{"id": 10, "item": "Book", "qty": 2, "status": "OPEN"}',
        }
    )
    ev2 = await net.record_raw_http_event(
        {
            "url": "http://127.0.0.1:9000/api/carts/10/checkout",
            "method": "POST",
            "resource_type": "fetch",
            "post_data": '{"confirm": true}',
            "status": 422,
            "content_type": "application/json",
            "response_body": '{"detail": "Minimum order 50"}',
        }
    )
    assert ev1 is not None and ev2 is not None

    s0 = StateSummary(url="http://127.0.0.1:9000/", route_path="/", state_hash="s0", title="Cart")
    s1 = StateSummary(
        url="http://127.0.0.1:9000/cart", route_path="/cart", state_hash="s1", title="Cart Filled"
    )
    s2 = StateSummary(
        url="http://127.0.0.1:9000/cart",
        route_path="/cart",
        state_hash="s2",
        title="Cart Error",
        text_excerpt="Minimum order 50",
    )

    actions = [
        ActionRecord(
            action_id="a1",
            element_identifier="#add-btn",
            action_type=ActionType.SUBMIT_FORM,
            initial_state=s0,
            resulting_state=s1,
            related_network_events=[ev1.event_id],
            observable_changes=ObservableDiff(state_hash_changed=True),
        ),
        ActionRecord(
            action_id="a2",
            element_identifier="#checkout-btn",
            action_type=ActionType.CLICK,
            initial_state=s1,
            resulting_state=s2,
            related_network_events=[ev2.event_id],
            observable_changes=ObservableDiff(state_hash_changed=True),
        ),
    ]

    report = net.analyze(
        title="CartBench", target_url="http://127.0.0.1:9000", action_records=actions
    )
    store = EvidenceStore()
    engine = BehavioralInferenceEngine(store)
    ir = engine.build_ir(
        project_id="proj_1",
        job_id="job_1",
        target_url="http://127.0.0.1:9000",
        actions=actions,
        network_report=report,
    )

    assert len(ir.states) == 3
    assert len(ir.transitions) == 2
    assert any(e.name == "Cart" for e in ir.entities)
    assert any(r.category == "state_guard" for r in ir.rules)
    assert all(r.evidence_refs for r in ir.rules)
    assert ir.aalpy_dot is not None
    assert store.count("job_1") >= 4
