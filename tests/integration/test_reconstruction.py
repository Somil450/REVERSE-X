"""Integration tests for Stages 8-10: backend, persistence restart, frontend, and export."""

import importlib.util
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from core.domain.behavior import BehavioralIR, IREntity, IRField, IRRule
from core.domain.discovery import ControlKind, DiscoveredControl, DiscoveryResult, PageSnapshot
from core.domain.models import EpistemicStatus
from core.domain.network import APIEndpoint, NetworkIntelligenceReport
from core.reconstruction.exporter import ArtifactExporter
from core.security.code_scanner import scan_directory


def _load_generated_app(backend_dir: Path, monkeypatch_sys_path: list[str]) -> object:
    sys.path.insert(0, str(backend_dir))
    monkeypatch_sys_path.append(str(backend_dir))
    for mod in ("main", "routes", "services", "models", "database", "schemas"):
        sys.modules.pop(mod, None)
    spec = importlib.util.spec_from_file_location("main", backend_dir / "main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


def test_full_stack_reconstruction_persistence_and_export(tmp_path: Path, monkeypatch) -> None:
    ir = BehavioralIR(
        project_id="proj_recon_demo",
        job_id="job_recon_demo",
        target_url="http://original-unavailable.invalid:9999",
        entities=[
            IREntity(
                name="Item",
                fields=[
                    IRField(name="id", field_type="integer"),
                    IRField(name="name", field_type="string"),
                    IRField(name="qty", field_type="integer"),
                ],
                evidence_refs=["ev_1"],
            )
        ],
        rules=[
            IRRule(
                name="Tiered Discount Rule",
                category="pricing",
                description="5% >= 50, 15% >= 100",
                predicate_expr=(
                    "tiered_discount({'tiers': ["
                    "{'min_spend': 50.0, 'rate': 0.05}, "
                    "{'min_spend': 100.0, 'rate': 0.15}]})"
                ),
                target_endpoint="POST /api/discount",
                epistemic_status=EpistemicStatus.INFERRED,
                evidence_refs=["ev_2"],
            )
        ],
    )
    network_report = NetworkIntelligenceReport(
        endpoints=[
            APIEndpoint(
                method="POST",
                path_template="/api/items",
                status_codes=[201],
                request_schema={
                    "type": "object",
                    "properties": {"name": {"type": "string"}, "qty": {"type": "integer"}},
                    "required": ["name", "qty"],
                },
                evidence_event_ids=["net_1"],
            ),
            APIEndpoint(
                method="GET",
                path_template="/api/items",
                status_codes=[200],
                evidence_event_ids=["net_2"],
            ),
            APIEndpoint(
                method="POST",
                path_template="/api/discount",
                status_codes=[200],
                request_schema={
                    "type": "object",
                    "properties": {"subtotal": {"type": "number"}},
                    "required": ["subtotal"],
                },
                evidence_event_ids=["net_3"],
            ),
        ]
    )
    discovery = DiscoveryResult(
        target_url="http://original-unavailable.invalid:9999",
        strategy="priority",
        pages=[
            PageSnapshot(
                url="http://original-unavailable.invalid:9999/",
                route_path="/",
                title="Storefront",
                state_hash="h0",
                controls=[
                    DiscoveredControl(
                        control_id="c1",
                        kind=ControlKind.TEXT_INPUT,
                        tag="input",
                        name="name",
                        selector="#name",
                    ),
                    DiscoveredControl(
                        control_id="c2",
                        kind=ControlKind.BUTTON,
                        tag="button",
                        name="Create",
                        selector="#create",
                    ),
                ],
            )
        ],
    )

    exporter = ArtifactExporter(
        generated_root=tmp_path / "generated",
        artifacts_root=tmp_path / "artifacts",
    )
    bundle = exporter.reconstruct_and_export(
        ir=ir, discovery=discovery, network_report=network_report
    )
    assert bundle["static_scan_passed"] is True
    assert Path(bundle["archive_path"]).exists()

    backend_dir = Path(bundle["project_dir"]) / "backend"
    frontend_dir = Path(bundle["project_dir"]) / "frontend"
    assert scan_directory(backend_dir).passed

    # Check frontend files do not reference original target URL in API client
    client_ts = (frontend_dir / "src" / "api" / "client.ts").read_text(encoding="utf-8")
    assert "original-unavailable.invalid" not in client_ts
    assert "callEndpoint0" in client_ts
    assert (frontend_dir / "src" / "App.tsx").exists()

    # Point reconstructed DB to an isolated sqlite file and verify persistence across restart
    db_file = tmp_path / "reconstructed_persist.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")

    added_paths: list[str] = []
    try:
        app1 = _load_generated_app(backend_dir, added_paths)
        with TestClient(app1) as client1:
            assert client1.get("/health").status_code == 200
            disc_resp = client1.post("/api/discount", json={"subtotal": 120})
            assert disc_resp.status_code == 200
            assert disc_resp.json()["discount"] == 18.0
            created = client1.post("/api/items", json={"name": "Widget", "qty": 4})
            assert created.status_code == 201

        # Simulate independent application restart by reloading module fresh
        app2 = _load_generated_app(backend_dir, added_paths)
        with TestClient(app2) as client2:
            listed = client2.get("/api/items")
            assert listed.status_code == 200
            items = listed.json()["items"]
            assert len(items) == 1
            assert items[0]["name"] == "Widget"
    finally:
        for p in added_paths:
            if p in sys.path:
                sys.path.remove(p)

    # Check evidence map traceability
    ev_map = json.loads((backend_dir / "evidence_map.json").read_text(encoding="utf-8"))
    assert len(ev_map["mappings"]) == 3
