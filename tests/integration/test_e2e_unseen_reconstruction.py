"""Stage F: Unseen end-to-end target reconstruction, original shutdown, and standalone check."""

import json
import socket
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from adapters.database.session import DatabaseManager
from apps.api.main import create_app
from core.config import Settings
from core.orchestration.service import AnalysisExecutionService
from core.security.code_scanner import scan_directory
from core.verification.sandbox import IsolatedSandboxRunner


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _create_unseen_freight_app() -> FastAPI:
    """Independently authored HTML+JS+REST target never referenced by core/ or benchmarks/."""
    app = FastAPI(title="Apex Freight Portal")

    class FreightInput(BaseModel):
        subtotal: float
        qty: int = 1

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return """<!doctype html>
<html>
<head><title>Apex Freight Portal</title></head>
<body>
  <h1>Apex Freight Estimator</h1>
  <nav><a href="/policy">Freight Policy</a></nav>
  <form id="quote-form" onsubmit="event.preventDefault(); getQuote();">
    <input id="subtotal" name="subtotal" type="number" value="40" />
    <button id="btn-quote" type="submit">Calculate Quote</button>
  </form>
  <pre id="quote-result"></pre>
  <script>
    async function getQuote() {
      const subtotal = Number(document.getElementById('subtotal').value || 40);
      const res = await fetch('/api/freight/quote', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({subtotal: subtotal, qty: 1})
      });
      const data = await res.json();
      document.getElementById('quote-result').textContent = JSON.stringify(data);
    }
  </script>
</body>
</html>"""

    @app.get("/policy", response_class=HTMLResponse)
    def policy_page() -> str:
        return "<html><body><h1>Freight Volume Rebate Policy</h1></body></html>"

    @app.get("/api/freight/ping")
    def ping() -> dict[str, str]:
        return {"service": "apex-freight", "status": "ok"}

    @app.post("/api/freight/quote")
    def quote(payload: FreightInput) -> dict[str, Any]:
        # Unseen hidden business rule: subtotal >= 65.0 -> 16% volume rebate
        eligible = payload.subtotal >= 65.0
        discount = round(payload.subtotal * 0.16, 2) if eligible else 0.0
        total = round(max(0.0, payload.subtotal - discount), 2)
        return {"discount": discount, "total": total, "eligible": eligible}

    return app


def _start_uvicorn_bg(app: FastAPI, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/api/freight/ping", timeout=0.5)
            if r.status_code == 200:
                return server, thread
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("Unseen target failed to start")


@pytest.mark.asyncio
async def test_stage_f_unseen_e2e_reconstruction_and_shutdown_independence(
    tmp_path: Path,
) -> None:
    orig_port = _free_port()
    server, srv_thread = _start_uvicorn_bg(_create_unseen_freight_app(), orig_port)
    target_url = f"http://127.0.0.1:{orig_port}"

    llm_calls: list[dict[str, Any]] = []

    class _LocalLLMHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            llm_calls.append(json.loads(raw))
            content = json.dumps(
                {
                    "hypotheses": [
                        {
                            "name": "LLM Proposed Flat 10%",
                            "description": "Generic 10% freight discount hypothesis",
                            "rule_kind": "percentage_discount",
                            "params": {"rate": 0.10},
                            "expression": "",
                        },
                        {
                            "name": "LLM Proposed Threshold 80 @ 15%",
                            "description": "Generic volume threshold hypothesis",
                            "rule_kind": "threshold_discount",
                            "params": {"min_spend": 80.0, "rate": 0.15},
                            "expression": "",
                        },
                    ]
                }
            )
            body = json.dumps(
                {
                    "id": "chatcmpl-stage-f",
                    "object": "chat.completion",
                    "model": "local-test-model",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
                    "usage": {"prompt_tokens": 52, "completion_tokens": 38, "total_tokens": 90},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    llm_server = HTTPServer(("127.0.0.1", 0), _LocalLLMHandler)
    llm_port = llm_server.server_address[1]
    llm_thread = threading.Thread(target=llm_server.serve_forever, daemon=True)
    llm_thread.start()

    db_file = tmp_path / "rx_stage_f.db"
    settings = Settings(
        _env_file=None,
        app_env="test",
        llm_provider="openai",
        llm_model="local-test-model",
        openai_api_key="test-token",
        openai_base_url=f"http://127.0.0.1:{llm_port}/v1",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        database_sync_url=f"sqlite:///{db_file.as_posix()}",
        generated_projects_dir=tmp_path / "generated",
        artifacts_dir=tmp_path / "artifacts",
    )
    db_mgr = DatabaseManager(settings.database_url)
    await db_mgr.create_schema()
    api_app = create_app(settings, db_manager=db_mgr)

    backend_dir: Path | None = None
    try:
        with TestClient(api_app) as client:
            # Give REVERSE-X ONLY the target URL and authorized ScopePolicy
            proj_resp = client.post(
                "/api/v1/projects",
                json={
                    "name": "Apex Freight E2E Audit",
                    "target_url": target_url,
                    "scope_policy": {
                        "allowed_domains": ["127.0.0.1"],
                        "allow_local_benchmark": True,
                        "require_approval_for_destructive": False,
                        "max_pages": 5,
                        "max_actions": 6,
                        "max_experiments": 8,
                        "max_repair_iterations": 2,
                    },
                },
            )
            assert proj_resp.status_code == 201, proj_resp.text
            proj_id = proj_resp.json()["id"]

            job_resp = client.post(
                "/api/v1/jobs", json={"project_id": proj_id, "auto_start": False}
            )
            assert job_resp.status_code == 201, job_resp.text
            job_id = job_resp.json()["id"]

            exec_svc: AnalysisExecutionService = api_app.state.exec_service
            await exec_svc.execute_job(job_id)

            final_job = client.get(f"/api/v1/jobs/{job_id}").json()
            assert final_job["status"] == "COMPLETED", final_job.get("error_message")

            ws_resp = client.get(f"/api/v1/jobs/{job_id}/workspace")
            assert ws_resp.status_code == 200
            ws = ws_resp.json()
            assert len(ws["network_report"]["endpoints"]) >= 1
            assert len(ws["behavioral_ir"]["rules"]) >= 1
            assert len(ws["behavioral_ir"]["boundary_intervals"]) >= 1
            assert ws["behavioral_ir"]["boundary_intervals"][0]["resolved_exact"] is True
            assert ws["behavioral_ir"]["boundary_intervals"][0]["resolved_value"] == 65.0
            assert ws["llm_tokens_used"] > 0
            assert len(llm_calls) >= 1

            exp_resp = client.get(f"/api/v1/jobs/{job_id}/export")
            assert exp_resp.status_code == 200
            zip_out = tmp_path / "exported_apex.zip"
            zip_out.write_bytes(exp_resp.content)
            with zipfile.ZipFile(zip_out) as zf:
                names = set(zf.namelist())
                for req_file in (
                    "backend/main.py",
                    "backend/routes.py",
                    "backend/services.py",
                    "backend/models.py",
                    "backend/database.py",
                    "backend/er_diagram.md",
                    "frontend/src/App.tsx",
                    "frontend/package.json",
                    "behavioral_ir.json",
                    "openapi.json",
                    "docker-compose.yml",
                    "EVIDENCE_REPORT.md",
                    "LIMITATIONS.md",
                    "README.md",
                ):
                    assert req_file in names

            project_dir = Path(ws["reconstruction"]["project_dir"])
            backend_dir = project_dir / "backend"
            assert scan_directory(backend_dir).passed
            print(
                "STAGE_F_TELEMETRY:",
                json.dumps(
                    {
                        "job_id": job_id,
                        "llm_calls": len(llm_calls),
                        "llm_tokens_used": ws["llm_tokens_used"],
                        "pages_visited": ws["discovery"]["pages_visited"],
                        "endpoints": [
                            ep["path_template"] for ep in ws["network_report"]["endpoints"]
                        ],
                        "rules": [r["predicate_expr"] for r in ws["behavioral_ir"]["rules"]],
                        "scare_interactions": sum(
                            len(s.get("experiment_history", [])) for s in ws["scare_results"]
                        ),
                        "repair_summary": ws.get("repair_summary"),
                        "nodes_executed": len(ws["execution_trace"]),
                    },
                    indent=2,
                ),
            )
    finally:
        await db_mgr.dispose()
        llm_server.shutdown()
        llm_server.server_close()
        # Shut down ORIGINAL unseen application completely
        server.should_exit = True
        srv_thread.join(timeout=5.0)

    # Confirm original unseen server is unreachable (impossible to forward requests)
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{target_url}/api/freight/ping", timeout=1.0)

    # Run reconstructed backend cleanly in isolated sandbox & verify autonomous behavior
    assert backend_dir is not None
    async with (
        IsolatedSandboxRunner().run_backend(backend_dir) as sb_url,
        httpx.AsyncClient(base_url=sb_url, timeout=5.0) as client,
    ):
        health = await client.get("/health")
        assert health.status_code == 200

        low = await client.post("/api/freight/quote", json={"subtotal": 20.0})
        below_false_62 = await client.post("/api/freight/quote", json={"subtotal": 62.0})
        just_below = await client.post("/api/freight/quote", json={"subtotal": 64.99})
        exact_edge = await client.post("/api/freight/quote", json={"subtotal": 65.0})
        high = await client.post("/api/freight/quote", json={"subtotal": 120.0})
        assert low.status_code == 200
        assert below_false_62.status_code == 200
        assert just_below.status_code == 200
        assert exact_edge.status_code == 200
        assert high.status_code == 200
        assert low.json()["discount"] == 0.0
        # Explicitly exposes the former 61.0 threshold defect:
        assert below_false_62.json()["discount"] == 0.0
        assert below_false_62.json()["eligible"] is False
        assert just_below.json()["discount"] == 0.0
        assert just_below.json()["eligible"] is False
        assert exact_edge.json()["discount"] == 10.4
        assert exact_edge.json()["eligible"] is True
        assert high.json()["discount"] == 19.2
        assert high.json()["total"] == 100.8
        assert high.json()["eligible"] is True
