"""Stage 4: Independent reconstruction of 3 complex unseen apps and post-shutdown checks."""

import asyncio
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from adapters.database.session import DatabaseManager
from apps.api.main import create_app
from core.config import Settings
from core.security.code_scanner import scan_directory
from core.verification.sandbox import IsolatedSandboxRunner


def _free_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_uvicorn(app: FastAPI, ping_path: str) -> tuple[str, uvicorn.Server, threading.Thread]:
    port = _free_port()
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{url}{ping_path}", timeout=0.5).status_code == 200:
                return url, server, thread
        except Exception:
            time.sleep(0.1)
    raise RuntimeError(f"Target failed to start on {url}")


# --- Application 1: Multi-endpoint shopping & persistent inventory store ---
def _create_shopvault_app() -> FastAPI:
    app = FastAPI(title="ShopVault Unseen")
    cart_items: list[dict[str, Any]] = []

    class CartItemIn(BaseModel):
        sku: str
        qty: int

    class QuoteIn(BaseModel):
        subtotal: float
        qty: int = 1

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return """<!doctype html><html><body>
        <h1>ShopVault</h1><a href="/catalog">Catalog</a>
        <input id="subtotal" type="number" value="40" />
        <button id="btn-quote" onclick="doQuote()">Price Order</button>
        <button id="btn-add" onclick="doAdd()">Add Stock</button>
        <div id="out"></div>
        <script>
          async function doQuote() {
            const s = Number(document.getElementById('subtotal').value || 40);
            const r = await fetch('/api/cart/quote', {
              method: 'POST', headers: {'Content-Type':'application/json'},
              body: JSON.stringify({subtotal: s, qty: 2})
            });
            document.getElementById('out').innerText = JSON.stringify(await r.json());
          }
          async function doAdd() {
            await fetch('/api/cart/items', {
              method: 'POST', headers: {'Content-Type':'application/json'},
              body: JSON.stringify({sku: 'sku-widget', qty: 3})
            });
            await fetch('/api/cart/items');
          }
        </script></body></html>"""

    @app.get("/catalog", response_class=HTMLResponse)
    def catalog() -> str:
        return "<html><body><h2>Catalog</h2></body></html>"

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"ok": "shopvault"}

    @app.post("/api/cart/quote")
    def quote(p: QuoteIn) -> dict[str, Any]:
        # Unseen cutoff 85.0 with 14% volume discount
        eligible = p.subtotal >= 85.0
        discount = round(p.subtotal * 0.14, 2) if eligible else 0.0
        return {
            "discount": discount,
            "total": round(p.subtotal - discount, 2),
            "eligible": eligible,
        }

    @app.post("/api/cart/items")
    def add_item(p: CartItemIn) -> dict[str, Any]:
        if p.qty < 1 or p.qty > 7:
            raise HTTPException(status_code=409, detail="Max 7 units per SKU")
        rec = {"id": len(cart_items) + 1, "sku": p.sku, "qty": p.qty}
        cart_items.append(rec)
        return rec

    @app.get("/api/cart/items")
    def list_items() -> dict[str, Any]:
        return {"items": list(cart_items)}

    return app


# --- Application 2: Persistent SQLite relational claims + role/threshold policy ---
def _create_corpledger_app() -> FastAPI:
    app = FastAPI(title="CorpLedger Unseen")
    db_file = Path(tempfile.mkdtemp(prefix="rx_s4_corp_")) / "private_corp.db"
    with sqlite3.connect(db_file) as conn:
        conn.execute("CREATE TABLE depts (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute(
            "CREATE TABLE claims (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "dept_id INTEGER, role TEXT, subtotal REAL, FOREIGN KEY(dept_id) REFERENCES depts(id))"
        )
        conn.execute("INSERT INTO depts VALUES (1, 'Engineering'), (2, 'Finance')")
        conn.commit()

    class ClaimIn(BaseModel):
        dept_id: int = 1
        role: str = "staff"
        subtotal: float = 50.0

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return """<!doctype html><html><body>
        <h1>CorpLedger</h1><a href="/policy">Expense Policy</a>
        <button id="btn-rebate" onclick="calcRebate()">Evaluate Stipend</button>
        <button id="btn-claim" onclick="saveClaim()">Log Claim</button>
        <script>
          async function calcRebate() {
            await fetch('/api/approvals/evaluate', {
              method: 'POST', headers: {'Content-Type':'application/json'},
              body: JSON.stringify({dept_id: 1, role: 'finance', subtotal: 60.0})
            });
          }
          async function saveClaim() {
            await fetch('/api/claims', {
              method: 'POST', headers: {'Content-Type':'application/json'},
              body: JSON.stringify({dept_id: 1, role: 'finance', subtotal: 60.0})
            });
            await fetch('/api/claims');
          }
        </script></body></html>"""

    @app.get("/policy", response_class=HTMLResponse)
    def policy() -> str:
        return "<html><body><h2>Rebate Policy</h2></body></html>"

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"ok": "corpledger"}

    @app.post("/api/approvals/evaluate")
    def eval_approval(p: ClaimIn) -> dict[str, Any]:
        # Unseen exclusive threshold > 112.0 at 12%
        eligible = p.subtotal > 112.0
        discount = round(p.subtotal * 0.12, 2) if eligible else 0.0
        return {
            "discount": discount,
            "total": round(p.subtotal - discount, 2),
            "eligible": eligible,
        }

    @app.post("/api/claims")
    def create_claim(p: ClaimIn) -> dict[str, Any]:
        with sqlite3.connect(db_file) as conn:
            cur = conn.execute(
                "INSERT INTO claims(dept_id, role, subtotal) VALUES (?, ?, ?)",
                (p.dept_id, p.role, p.subtotal),
            )
            conn.commit()
            cid = cur.lastrowid
        return {"id": cid, "dept_id": p.dept_id, "role": p.role, "subtotal": p.subtotal}

    @app.get("/api/claims")
    def list_claims() -> dict[str, Any]:
        with sqlite3.connect(db_file) as conn:
            rows = conn.execute("SELECT id, dept_id, role, subtotal FROM claims").fetchall()
        return {
            "items": [{"id": r[0], "dept_id": r[1], "role": r[2], "subtotal": r[3]} for r in rows]
        }

    return app


# --- Application 3: Multi-step state workflow & async worker event queue ---
def _create_dispatchflow_app() -> FastAPI:
    app = FastAPI(title="DispatchFlow Unseen")
    events: dict[str, str] = {}
    q: asyncio.Queue[str] = asyncio.Queue()

    async def _worker() -> None:
        while not q.empty():
            eid = await q.get()
            await asyncio.sleep(0.01)
            events[eid] = "PROCESSED"
            q.task_done()

    class TransitionIn(BaseModel):
        current_state: str

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return """<!doctype html><html><body>
        <h1>DispatchFlow</h1><a href="/queue">Async Queue</a>
        <button id="btn-adv" onclick="adv()">Advance Task</button>
        <button id="btn-q" onclick="enq()">Dispatch Async Event</button>
        <script>
          async function adv() {
            await fetch('/api/workflow/advance', {
              method: 'POST', headers: {'Content-Type':'application/json'},
              body: JSON.stringify({current_state: 'QUEUED'})
            });
          }
          async function enq() {
            await fetch('/api/events', {
              method: 'POST', headers: {'Content-Type':'application/json'},
              body: JSON.stringify({topic: 'parcel.shipped'})
            });
            await fetch('/api/events');
          }
        </script></body></html>"""

    @app.get("/queue", response_class=HTMLResponse)
    def queue_page() -> str:
        return "<html><body><h2>Queue Status</h2></body></html>"

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"ok": "dispatchflow"}

    @app.post("/api/workflow/advance")
    def advance(p: TransitionIn) -> dict[str, Any]:
        # Unseen multi-state guard: strictly QUEUED or VERIFIED -> DISPATCHED
        if p.current_state not in {"QUEUED", "VERIFIED"}:
            raise HTTPException(status_code=409, detail="Invalid transition source state")
        return {"accepted": True, "next_state": "DISPATCHED", "status_code": 200}

    @app.post("/api/events")
    async def enqueue(payload: dict[str, Any]) -> dict[str, Any]:
        eid = f"ev_{len(events) + 1}"
        events[eid] = "QUEUED"
        await q.put(eid)
        asyncio.create_task(_worker())
        return {"id": eid, "topic": payload.get("topic", "default"), "status": "QUEUED"}

    @app.get("/api/events")
    def list_events() -> dict[str, Any]:
        return {"items": [{"event_id": k, "status": v} for k, v in events.items()]}

    return app


async def _reconstruct_and_verify_app(
    *,
    tmp_path: Path,
    name: str,
    target_url: str,
    llm_port: int,
    orig_server: uvicorn.Server,
    orig_thread: threading.Thread,
) -> tuple[dict[str, Any], Path]:
    db_file = tmp_path / f"{name}.db"
    cfg = Settings(
        _env_file=None,
        app_env="test",
        llm_provider="openai",
        llm_model="local-stage4-model",
        openai_api_key="test-token",
        openai_base_url=f"http://127.0.0.1:{llm_port}/v1",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        database_sync_url=f"sqlite:///{db_file.as_posix()}",
        generated_projects_dir=tmp_path / f"gen_{name}",
        artifacts_dir=tmp_path / f"art_{name}",
    )
    db_mgr = DatabaseManager(cfg.database_url)
    await db_mgr.create_schema()
    api_app = create_app(cfg, db_manager=db_mgr)
    try:
        with TestClient(api_app) as client:
            proj = client.post(
                "/api/v1/projects",
                json={
                    "name": f"Stage4-{name}",
                    "target_url": target_url,
                    "scope_policy": {
                        "allowed_domains": ["127.0.0.1"],
                        "allow_local_benchmark": True,
                        "require_approval_for_destructive": False,
                        "max_pages": 5,
                        "max_actions": 8,
                        "max_experiments": 8,
                        "max_repair_iterations": 2,
                    },
                },
            ).json()
            job = client.post(
                "/api/v1/jobs", json={"project_id": proj["id"], "auto_start": False}
            ).json()
            await api_app.state.exec_service.execute_job(job["id"])
            final_job = client.get(f"/api/v1/jobs/{job['id']}").json()
            assert final_job["status"] == "COMPLETED", final_job.get("error_message")

            ws = client.get(f"/api/v1/jobs/{job['id']}/workspace").json()
            exp = client.get(f"/api/v1/jobs/{job['id']}/export")
            assert exp.status_code == 200
            zip_file = tmp_path / f"{name}_export.zip"
            zip_file.write_bytes(exp.content)
            with zipfile.ZipFile(zip_file) as zf:
                names = set(zf.namelist())
                for req in (
                    "backend/main.py",
                    "backend/routes.py",
                    "backend/services.py",
                    "backend/models.py",
                    "backend/er_diagram.md",
                    "frontend/src/App.tsx",
                    "tests/test_generated_api.py",
                    "docker-compose.yml",
                    "EVIDENCE_REPORT.md",
                ):
                    assert req in names, f"Missing {req} in {name}"
            proj_dir = Path(ws["reconstruction"]["project_dir"])
            assert scan_directory(proj_dir / "backend").passed

            # Run the generated project's own smoke tests directly
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    str(proj_dir / "tests" / "test_generated_api.py"),
                    "-q",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, proc.stdout + proc.stderr
            return ws, proj_dir
    finally:
        await db_mgr.dispose()
        orig_server.should_exit = True
        orig_thread.join(timeout=5.0)


@pytest.mark.asyncio
async def test_stage4_three_complex_unseen_apps_standalone_verification(tmp_path: Path) -> None:
    # Local OpenAI-compat HTTP endpoint providing generic proposals with zero target leakage
    class _Stage4LLMHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            content = json.dumps({"hypotheses": []})
            body = json.dumps(
                {
                    "id": "s4-llm",
                    "object": "chat.completion",
                    "model": "local-stage4-model",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
                    "usage": {"prompt_tokens": 35, "completion_tokens": 12, "total_tokens": 47},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    llm_srv = ThreadingHTTPServer(("127.0.0.1", 0), _Stage4LLMHandler)
    llm_port = llm_srv.server_address[1]
    llm_thread = threading.Thread(target=llm_srv.serve_forever, daemon=True)
    llm_thread.start()

    results_summary: list[dict[str, Any]] = []
    try:
        # 1. ShopVault
        url1, srv1, t1 = _start_uvicorn(_create_shopvault_app(), "/api/ping")
        ws1, pdir1 = await _reconstruct_and_verify_app(
            tmp_path=tmp_path,
            name="shopvault",
            target_url=url1,
            llm_port=llm_port,
            orig_server=srv1,
            orig_thread=t1,
        )
        with pytest.raises(httpx.HTTPError):
            httpx.get(f"{url1}/api/ping", timeout=1.0)
        async with (
            IsolatedSandboxRunner().run_backend(pdir1 / "backend") as sb1,
            httpx.AsyncClient(base_url=sb1, timeout=5.0) as c1,
        ):
            r_low = await c1.post("/api/cart/quote", json={"subtotal": 84.99, "qty": 2})
            r_edge = await c1.post("/api/cart/quote", json={"subtotal": 85.0, "qty": 2})
            r_add = await c1.post("/api/cart/items", json={"sku": "sku-99", "qty": 3})
            r_list = await c1.get("/api/cart/items")
            assert r_low.status_code == 200 and r_low.json()["eligible"] is False
            assert r_edge.status_code == 200 and r_edge.json()["eligible"] is True
            assert r_edge.json()["discount"] == 11.9
            assert r_add.status_code in {200, 201}
            assert len(r_list.json().get("items", [])) >= 1
        results_summary.append(
            {
                "app": "ShopVault",
                "endpoints": len(ws1["network_report"]["endpoints"]),
                "rules": [r["predicate_expr"] for r in ws1["behavioral_ir"]["rules"]],
            }
        )

        # 2. CorpLedger
        url2, srv2, t2 = _start_uvicorn(_create_corpledger_app(), "/api/ping")
        ws2, pdir2 = await _reconstruct_and_verify_app(
            tmp_path=tmp_path,
            name="corpledger",
            target_url=url2,
            llm_port=llm_port,
            orig_server=srv2,
            orig_thread=t2,
        )
        with pytest.raises(httpx.HTTPError):
            httpx.get(f"{url2}/api/ping", timeout=1.0)
        async with (
            IsolatedSandboxRunner().run_backend(pdir2 / "backend") as sb2,
            httpx.AsyncClient(base_url=sb2, timeout=5.0) as c2,
        ):
            r_at = await c2.post(
                "/api/approvals/evaluate",
                json={"dept_id": 1, "role": "finance", "subtotal": 112.0},
            )
            r_above = await c2.post(
                "/api/approvals/evaluate",
                json={"dept_id": 1, "role": "finance", "subtotal": 112.01},
            )
            r_claim = await c2.post(
                "/api/claims",
                json={"dept_id": 2, "role": "director", "subtotal": 200.0},
            )
            r_claims_get = await c2.get("/api/claims")
            assert r_at.status_code == 200 and r_at.json()["eligible"] is False
            assert r_above.status_code == 200 and r_above.json()["eligible"] is True
            assert r_claim.status_code in {200, 201}
            assert len(r_claims_get.json().get("items", [])) >= 1
        results_summary.append(
            {
                "app": "CorpLedger",
                "endpoints": len(ws2["network_report"]["endpoints"]),
                "rules": [r["predicate_expr"] for r in ws2["behavioral_ir"]["rules"]],
            }
        )

        # 3. DispatchFlow
        url3, srv3, t3 = _start_uvicorn(_create_dispatchflow_app(), "/api/ping")
        ws3, pdir3 = await _reconstruct_and_verify_app(
            tmp_path=tmp_path,
            name="dispatchflow",
            target_url=url3,
            llm_port=llm_port,
            orig_server=srv3,
            orig_thread=t3,
        )
        with pytest.raises(httpx.HTTPError):
            httpx.get(f"{url3}/api/ping", timeout=1.0)
        async with (
            IsolatedSandboxRunner().run_backend(pdir3 / "backend") as sb3,
            httpx.AsyncClient(base_url=sb3, timeout=5.0) as c3,
        ):
            r_ok = await c3.post("/api/workflow/advance", json={"current_state": "QUEUED"})
            r_ok2 = await c3.post("/api/workflow/advance", json={"current_state": "VERIFIED"})
            r_bad = await c3.post("/api/workflow/advance", json={"current_state": "DRAFT"})
            r_ev = await c3.post("/api/events", json={"topic": "audit.ev"})
            assert r_ok.status_code == 200 and r_ok.json()["next_state"] == "DISPATCHED"
            assert r_ok2.status_code == 200 and r_ok2.json()["next_state"] == "DISPATCHED"
            assert r_bad.status_code == 409
            assert r_ev.status_code in {200, 201}
        results_summary.append(
            {
                "app": "DispatchFlow",
                "endpoints": len(ws3["network_report"]["endpoints"]),
                "rules": [r["predicate_expr"] for r in ws3["behavioral_ir"]["rules"]],
            }
        )
        print("STAGE_4_SUMMARY:", json.dumps(results_summary, indent=2))
    finally:
        llm_srv.shutdown()
        llm_srv.server_close()
