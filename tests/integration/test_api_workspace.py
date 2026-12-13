"""End-to-end API + Execution Service test against a live controlled web application."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from adapters.database.session import DatabaseManager
from apps.api.main import create_app
from core.config import Settings
from core.orchestration.service import AnalysisExecutionService

_TARGET_HTML = """<!doctype html>
<html><head><title>Mini Discount Cart</title></head><body>
  <h1>Mini Store</h1>
  <form id="calc-form" onsubmit="event.preventDefault(); calc();">
    <input id="subtotal" name="subtotal" type="number" value="120" />
    <button type="submit" id="calc-btn">Calculate</button>
  </form>
  <div id="out"></div>
  <script>
    async function calc() {
      const subtotal = Number(document.getElementById('subtotal').value);
      const res = await fetch('/api/discount', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({subtotal})
      });
      const data = await res.json();
      document.getElementById('out').innerText = JSON.stringify(data);
    }
  </script>
</body></html>"""


@pytest.fixture()
def target_app() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(_TARGET_HTML.encode("utf-8"))

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            subtotal = float(body.get("subtotal", 0.0))
            rate = 0.15 if subtotal >= 100 else (0.05 if subtotal >= 50 else 0.0)
            disc = round(subtotal * rate, 2)
            resp = {"discount": disc, "total": round(subtotal - disc, 2), "eligible": rate > 0}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


async def test_end_to_end_job_execution_workspace_and_export(
    target_app: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "e2e.db"
    cfg = Settings(
        _env_file=None,
        app_env="test",
        llm_provider="mock",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        database_sync_url=f"sqlite:///{db_file.as_posix()}",
        generated_projects_dir=tmp_path / "generated",
        artifacts_dir=tmp_path / "artifacts",
    )
    db_mgr = DatabaseManager(cfg.database_url)
    await db_mgr.create_schema()
    app = create_app(cfg, db_manager=db_mgr)

    try:
        with TestClient(app) as client:
            proj = client.post(
                "/api/v1/projects",
                json={
                    "name": "Mini Discount Store",
                    "target_url": target_app,
                    "scope_policy": {"allow_local_benchmark": True, "max_pages": 5},
                },
            ).json()
            job = client.post(
                "/api/v1/jobs", json={"project_id": proj["id"], "auto_start": False}
            ).json()
            job_id = job["id"]

            exec_svc: AnalysisExecutionService = app.state.exec_service
            await exec_svc.execute_job(job_id)

            final_job = client.get(f"/api/v1/jobs/{job_id}").json()
            assert final_job["status"] == "COMPLETED"

            ws = client.get(f"/api/v1/jobs/{job_id}/workspace").json()
            assert ws["discovery"]["pages_visited"] >= 1
            assert len(ws["network_report"]["endpoints"]) >= 1
            assert ws["reconstruction"]["static_scan_passed"] is True
            assert "backend/main.py" in ws["generated_files"]
            assert ws["repair_summary"]["final_report"]["match_rate"] == 1.0

            # Read file + block path traversal
            f_ok = client.get(f"/api/v1/jobs/{job_id}/files?path=backend/main.py")
            assert f_ok.status_code == 200
            assert "FastAPI" in f_ok.json()["content"]

            f_bad = client.get(f"/api/v1/jobs/{job_id}/files?path=../../pyproject.toml")
            assert f_bad.status_code == 403

            # Download export zip
            zip_resp = client.get(f"/api/v1/jobs/{job_id}/export")
            assert zip_resp.status_code == 200
            assert zip_resp.headers["content-type"] == "application/zip"

            metrics = client.get("/api/v1/system/metrics").json()
            assert metrics["total_projects"] == 1
            assert metrics["total_jobs"] == 1

            # Launch live preview runtime (fast backend verification without network npm fetch)
            import httpx

            monkeypatch.setattr("core.reconstruction.preview.shutil.which", lambda _name: None)
            prev_start = client.post(f"/api/v1/jobs/{job_id}/preview/start")
            assert prev_start.status_code == 200
            prev_data = prev_start.json()
            assert prev_data["status"] == "backend_only"
            assert prev_data["backend_url"]
            assert len(prev_data["architecture_map"]) == 3
            health_r = httpx.get(f"{prev_data['backend_url']}/health", timeout=3.0)
            assert health_r.status_code == 200
            assert client.get(f"/api/v1/jobs/{job_id}/preview").json()["status"] == "backend_only"
            assert client.post(f"/api/v1/jobs/{job_id}/preview/stop").json()["status"] == "stopped"
    finally:
        await db_mgr.dispose()
