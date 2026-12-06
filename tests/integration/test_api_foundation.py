"""Integration tests for Stage 1 FastAPI foundation, DB persistence, and job lifecycle."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from adapters.database.session import DatabaseManager
from apps.api.main import create_app
from core.config import Settings


@pytest.fixture()
def api_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "test_foundation.db"
    cfg = Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        database_sync_url=f"sqlite:///{db_file.as_posix()}",
        generated_projects_dir=tmp_path / "generated",
        artifacts_dir=tmp_path / "artifacts",
    )
    db_mgr = DatabaseManager(cfg.database_url)
    app = create_app(cfg, db_manager=db_mgr)

    import asyncio

    asyncio.run(db_mgr.create_schema())
    with TestClient(app) as client:
        yield client
    asyncio.run(db_mgr.dispose())


def test_health_and_readiness(api_client: TestClient) -> None:
    live = api_client.get("/health")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"

    ready = api_client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["database"] == "connected"


def test_project_crud_and_job_lifecycle(api_client: TestClient) -> None:
    # Create project
    create_resp = api_client.post(
        "/api/v1/projects",
        json={
            "name": "CartCore Target",
            "target_url": "http://127.0.0.1:9001",
            "description": "Controlled test target",
            "scope_policy": {"allow_local_benchmark": True, "max_actions": 50},
        },
    )
    assert create_resp.status_code == 201
    project = create_resp.json()
    project_id = project["id"]
    assert project["scope_policy"]["allowed_domains"] == ["127.0.0.1"]
    assert project["scope_policy"]["max_actions"] == 50

    # List and fetch project
    assert len(api_client.get("/api/v1/projects").json()) == 1
    assert api_client.get(f"/api/v1/projects/{project_id}").status_code == 200

    # Update project
    patch_resp = api_client.patch(
        f"/api/v1/projects/{project_id}",
        json={"description": "Updated target description"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["description"] == "Updated target description"

    # Create job with auto_start -> VALIDATING
    job_resp = api_client.post(
        "/api/v1/jobs",
        json={"project_id": project_id, "auto_start": True},
    )
    assert job_resp.status_code == 201
    job = job_resp.json()
    job_id = job["id"]
    assert job["status"] == "VALIDATING"

    # Transition VALIDATING -> EXPLORING
    tr1 = api_client.post(
        f"/api/v1/jobs/{job_id}/transition",
        json={"target_status": "EXPLORING", "reason": "scope_ok", "node_name": "discovery"},
    )
    assert tr1.status_code == 200
    assert tr1.json()["status"] == "EXPLORING"
    assert tr1.json()["current_node"] == "discovery"

    # Pause & Resume
    paused = api_client.post(f"/api/v1/jobs/{job_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["status"] == "PAUSED"
    assert paused.json()["paused_from_status"] == "EXPLORING"

    resumed = api_client.post(f"/api/v1/jobs/{job_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "EXPLORING"

    # Illegal transition EXPLORING -> COMPLETED directly
    illegal = api_client.post(
        f"/api/v1/jobs/{job_id}/transition",
        json={"target_status": "COMPLETED"},
    )
    assert illegal.status_code == 409
    assert illegal.json()["error"] == "invalid_state_transition"

    # Cancel job
    cancelled = api_client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    # Verify audit event trail
    events = api_client.get(f"/api/v1/jobs/{job_id}/events").json()
    assert [e["to_status"] for e in events] == [
        "CREATED",
        "VALIDATING",
        "EXPLORING",
        "PAUSED",
        "EXPLORING",
        "CANCELLED",
    ]

    # Delete project cascades
    del_resp = api_client.delete(f"/api/v1/projects/{project_id}")
    assert del_resp.status_code == 204
    assert api_client.get(f"/api/v1/projects/{project_id}").status_code == 404
