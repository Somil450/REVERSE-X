"""Stage 7 independent reconstruction verification across 4 new unseen multi-feature apps."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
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


def _boot_uvicorn(app: FastAPI, ping_path: str) -> tuple[str, uvicorn.Server, threading.Thread]:
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{url}{ping_path}", timeout=0.5).status_code == 200:
                return url, srv, th
        except Exception:
            time.sleep(0.1)
    raise RuntimeError(f"Target failed to start on {url}")


# --- App 1: FreightGrid (Multivariate modulo+zone+threshold + shipment SQLite persistence) ---
def _app_freightgrid() -> FastAPI:
    app = FastAPI(title="FreightGrid Independent")
    db_path = Path(tempfile.mkdtemp(prefix="rx_v11_fg_")) / "freight.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE hubs (id INTEGER PRIMARY KEY, code TEXT)")
        conn.execute(
            "CREATE TABLE shipments (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "hub_id INTEGER, zone TEXT, weight_kg INTEGER, subtotal REAL, "
            "FOREIGN KEY(hub_id) REFERENCES hubs(id))"
        )
        conn.execute("INSERT INTO hubs VALUES (1, 'EU-NORTH'), (2, 'NA-EAST')")
        conn.commit()

    class RateReq(BaseModel):
        zone: str = "us"
        weight_kg: int = 3
        subtotal: float = 50.0

    class ShipReq(BaseModel):
        hub_id: int = 1
        zone: str = "us"
        weight_kg: int = 3
        subtotal: float = 50.0

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>FreightGrid</h1>
        <button id="b-r" onclick="rate()">Rate Cargo</button>
        <button id="b-s" onclick="ship()">Create Shipment</button>
        <script>
          async function rate() {
            await fetch('/api/freight/rate', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({zone: 'us', weight_kg: 3, subtotal: 50.0})});
          }
          async function ship() {
            await fetch('/api/shipments', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({hub_id: 1, zone: 'us', weight_kg: 3, subtotal: 50.0})});
            await fetch('/api/shipments');
          }
        </script></body></html>"""

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "freightgrid"}

    @app.post("/api/freight/rate")
    def calc_rate(p: RateReq) -> dict[str, Any]:
        # Unseen coupled rule: zone == 'eu' and weight_kg % 2 == 0 and subtotal >= 75.0 -> 12.5
        fee = 12.5 if (p.zone == "eu" and p.weight_kg % 2 == 0 and p.subtotal >= 75.0) else 0.0
        return {"surcharge": fee, "total": round(p.subtotal + fee, 2)}

    @app.post("/api/shipments")
    def create_shipment(p: ShipReq) -> dict[str, Any]:
        with sqlite3.connect(db_path) as conn:
            cur = conn.execute(
                "INSERT INTO shipments(hub_id, zone, weight_kg, subtotal) VALUES (?, ?, ?, ?)",
                (p.hub_id, p.zone, p.weight_kg, p.subtotal),
            )
            conn.commit()
            sid = cur.lastrowid
        return {"id": sid, "zone": p.zone, "weight_kg": p.weight_kg, "subtotal": p.subtotal}

    @app.get("/api/shipments")
    def list_shipments() -> dict[str, Any]:
        with sqlite3.connect(db_path) as conn:
            rows = conn.execute(
                "SELECT id, hub_id, zone, weight_kg, subtotal FROM shipments"
            ).fetchall()
        return {
            "items": [
                {"id": r[0], "hub_id": r[1], "zone": r[2], "weight_kg": r[3], "subtotal": r[4]}
                for r in rows
            ]
        }

    return app


# --- App 2: RetailVault (Piecewise ceiling rounding + two-sided [3..8] reserve cap) ---
def _app_retailvault() -> FastAPI:
    app = FastAPI(title="RetailVault Independent")
    orders: list[dict[str, Any]] = []

    class PriceIn(BaseModel):
        subtotal: float

    class OrderIn(BaseModel):
        sku: str = "ITEM-9"
        qty: int = 4

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>RetailVault</h1>
        <button id="b-p" onclick="pr()">Quote Bundle</button>
        <button id="b-o" onclick="ord()">Reserve Units</button>
        <script>
          async function pr() {
            await fetch('/api/pricing/calc', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({subtotal: 20.0})});
          }
          async function ord() {
            await fetch('/api/orders/reserve', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({sku: 'ITEM-9', qty: 5})});
            await fetch('/api/orders/reserve');
          }
        </script></body></html>"""

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "retailvault"}

    @app.post("/api/pricing/calc")
    def calc_price(p: PriceIn) -> dict[str, Any]:
        rate = (
            Decimal("0.15")
            if p.subtotal >= 120.0
            else (Decimal("0.06") if p.subtotal >= 30.0 else Decimal("0"))
        )
        raw = Decimal(str(p.subtotal)) * rate
        disc = float(raw.quantize(Decimal("0.01"), rounding=ROUND_CEILING))
        return {"discount": disc, "total": round(p.subtotal - disc, 2), "eligible": rate > 0}

    @app.post("/api/orders/reserve")
    def reserve(p: OrderIn) -> dict[str, Any]:
        if p.qty < 3 or p.qty > 8:
            raise HTTPException(status_code=409, detail="Order units must stay within [3, 8]")
        rec = {"id": len(orders) + 1, "sku": p.sku, "qty": p.qty}
        orders.append(rec)
        return rec

    @app.get("/api/orders/reserve")
    def list_orders() -> dict[str, Any]:
        return {"items": list(orders)}

    return app


# --- App 3: DocuReview (3-source state machine + relational folders -> docs persistence) ---
def _app_docureview() -> FastAPI:
    app = FastAPI(title="DocuReview Independent")
    db_path = Path(tempfile.mkdtemp(prefix="rx_v11_doc_")) / "docs_private.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE folders (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute(
            "CREATE TABLE docs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "folder_id INTEGER, title TEXT, status TEXT, "
            "FOREIGN KEY(folder_id) REFERENCES folders(id))"
        )
        conn.execute("INSERT INTO folders VALUES (1, 'Compliance'), (2, 'Engineering')")
        conn.commit()

    class PromoteIn(BaseModel):
        current_state: str

    class DocIn(BaseModel):
        folder_id: int = 1
        title: str = "Spec"
        status: str = "DRAFT"

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>DocuReview</h1>
        <button id="b-pr" onclick="prom()">Publish Document</button>
        <button id="b-dc" onclick="addDoc()">Create Document</button>
        <script>
          async function prom() {
            await fetch('/api/docs/promote', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({current_state: 'DRAFT'})});
          }
          async function addDoc() {
            await fetch('/api/docs', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({folder_id: 1, title: 'Spec', status: 'DRAFT'})});
            await fetch('/api/docs');
          }
        </script></body></html>"""

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "docureview"}

    @app.post("/api/docs/promote")
    def promote(p: PromoteIn) -> dict[str, Any]:
        if p.current_state not in {"DRAFT", "REVIEW", "ESCALATED"}:
            raise HTTPException(status_code=409, detail="Cannot publish from current state")
        return {"accepted": True, "next_state": "PUBLISHED", "status_code": 200}

    @app.post("/api/docs")
    def add_doc(p: DocIn) -> dict[str, Any]:
        with sqlite3.connect(db_path) as conn:
            cur = conn.execute(
                "INSERT INTO docs(folder_id, title, status) VALUES (?, ?, ?)",
                (p.folder_id, p.title, p.status),
            )
            conn.commit()
            did = cur.lastrowid
        return {"id": did, "folder_id": p.folder_id, "title": p.title, "status": p.status}

    @app.get("/api/docs")
    def list_docs() -> dict[str, Any]:
        with sqlite3.connect(db_path) as conn:
            rows = conn.execute("SELECT id, folder_id, title, status FROM docs").fetchall()
        return {
            "items": [{"id": r[0], "folder_id": r[1], "title": r[2], "status": r[3]} for r in rows]
        }

    return app


# --- App 4: LabQuota (Exclusive > 82.5, round_half_up tie rounding + grant persistence) ---
def _app_labquota() -> FastAPI:
    app = FastAPI(title="LabQuota Independent")
    grants: list[dict[str, Any]] = []

    class GrantQuote(BaseModel):
        subtotal: float

    class GrantSave(BaseModel):
        lab: str = "bio"
        subtotal: float = 90.0

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>LabQuota</h1>
        <button id="b-q" onclick="gq()">Evaluate Grant</button>
        <button id="b-s" onclick="gs()">Record Grant</button>
        <script>
          async function gq() {
            await fetch('/api/grants/eval', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({subtotal: 40.0})});
          }
          async function gs() {
            await fetch('/api/grants', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({lab: 'bio', subtotal: 90.0})});
            await fetch('/api/grants');
          }
        </script></body></html>"""

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "labquota"}

    @app.post("/api/grants/eval")
    def eval_grant(p: GrantQuote) -> dict[str, Any]:
        eligible = p.subtotal > 82.5
        if not eligible:
            return {"discount": 0.0, "total": round(p.subtotal, 2), "eligible": False}
        raw = Decimal(str(p.subtotal)) * Decimal("0.10")
        disc = float(raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        return {"discount": disc, "total": round(p.subtotal - disc, 2), "eligible": True}

    @app.post("/api/grants")
    def save_grant(p: GrantSave) -> dict[str, Any]:
        rec = {"id": len(grants) + 1, "lab": p.lab, "subtotal": p.subtotal}
        grants.append(rec)
        return rec

    @app.get("/api/grants")
    def list_grants() -> dict[str, Any]:
        return {"items": list(grants)}

    return app


async def _run_app_pipeline(
    *, tmp_path: Path, slug: str, app: FastAPI
) -> tuple[dict[str, Any], Path, str]:
    target_url, orig_srv, orig_th = _boot_uvicorn(app, "/api/ping")
    db_file = tmp_path / f"{slug}.db"
    cfg = Settings(
        _env_file=None,
        app_env="test",
        llm_provider="mock",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        database_sync_url=f"sqlite:///{db_file.as_posix()}",
        generated_projects_dir=tmp_path / f"gen_{slug}",
        artifacts_dir=tmp_path / f"art_{slug}",
    )
    db_mgr = DatabaseManager(cfg.database_url)
    await db_mgr.create_schema()
    fastapi_app = create_app(cfg, db_manager=db_mgr)

    try:
        with TestClient(fastapi_app) as client:
            proj = client.post(
                "/api/v1/projects",
                json={
                    "name": f"v11_{slug}",
                    "target_url": target_url,
                    "scope_policy": {
                        "allowed_domains": ["127.0.0.1"],
                        "allow_local_benchmark": True,
                        "require_approval_for_destructive": False,
                        "max_pages": 4,
                        "max_actions": 10,
                        "max_experiments": 12,
                        "max_repair_iterations": 2,
                    },
                },
            ).json()
            job = client.post(
                "/api/v1/jobs", json={"project_id": proj["id"], "auto_start": False}
            ).json()
            await fastapi_app.state.exec_service.execute_job(job["id"])
            final_job = client.get(f"/api/v1/jobs/{job['id']}").json()
            assert final_job["status"] == "COMPLETED", final_job.get("error_message")

            ws = client.get(f"/api/v1/jobs/{job['id']}/workspace").json()
            exp = client.get(f"/api/v1/jobs/{job['id']}/export")
            assert exp.status_code == 200
            zip_path = tmp_path / f"{slug}.zip"
            zip_path.write_bytes(exp.content)
            with zipfile.ZipFile(zip_path) as zf:
                names = set(zf.namelist())
                assert "backend/main.py" in names
                assert "frontend/src/App.tsx" in names
                assert "tests/test_generated_api.py" in names

            pdir = Path(ws["reconstruction"]["project_dir"])
            assert scan_directory(pdir / "backend").passed
            gen_test = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    str(pdir / "tests" / "test_generated_api.py"),
                    "-q",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert gen_test.returncode == 0, gen_test.stdout + gen_test.stderr
    finally:
        orig_srv.should_exit = True
        orig_th.join(timeout=5.0)
        await db_mgr.dispose()

    return ws, pdir, target_url


@pytest.mark.asyncio
async def test_v11_four_independent_unseen_applications_full_verification(tmp_path: Path) -> None:
    """Verify all v1.1 capabilities end-to-end after shutting down each original target."""
    report: list[dict[str, Any]] = []

    # 1. FreightGrid: Multivariate modulo+zone+threshold + relational SQLite
    _, p1, u1 = await _run_app_pipeline(
        tmp_path=tmp_path, slug="freightgrid", app=_app_freightgrid()
    )
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u1}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p1 / "backend") as sb1,
        httpx.AsyncClient(base_url=sb1, timeout=5.0) as c1,
    ):
        r_hit = (
            await c1.post(
                "/api/freight/rate", json={"zone": "eu", "weight_kg": 4, "subtotal": 80.0}
            )
        ).json()
        r_odd = (
            await c1.post(
                "/api/freight/rate", json={"zone": "eu", "weight_kg": 3, "subtotal": 80.0}
            )
        ).json()
        r_low = (
            await c1.post(
                "/api/freight/rate", json={"zone": "eu", "weight_kg": 4, "subtotal": 60.0}
            )
        ).json()
        r_us = (
            await c1.post(
                "/api/freight/rate", json={"zone": "us", "weight_kg": 4, "subtotal": 80.0}
            )
        ).json()
        s_post = await c1.post(
            "/api/shipments", json={"hub_id": 1, "zone": "eu", "weight_kg": 4, "subtotal": 80.0}
        )
        s_get = await c1.get("/api/shipments")
        c_fg = {
            "mv_hit_eu_even_75plus": r_hit.get("surcharge") == 12.5,
            "mv_miss_odd_weight": r_odd.get("surcharge", 0.0) == 0.0,
            "mv_miss_below_75": r_low.get("surcharge", 0.0) == 0.0,
            "mv_miss_wrong_zone": r_us.get("surcharge", 0.0) == 0.0,
            "ship_persist_post": s_post.status_code in {200, 201},
            "ship_persist_get": len(s_get.json().get("items", [])) >= 1,
        }
    report.append(
        {"app": "FreightGrid", "passed": sum(c_fg.values()), "total": len(c_fg), "checks": c_fg}
    )
    assert all(c_fg.values()), f"FreightGrid checks failed: {c_fg}"

    # 2. RetailVault: Piecewise ceiling rounding + two-sided [3..8] reserve cap
    _, p2, u2 = await _run_app_pipeline(
        tmp_path=tmp_path, slug="retailvault", app=_app_retailvault()
    )
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u2}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p2 / "backend") as sb2,
        httpx.AsyncClient(base_url=sb2, timeout=5.0) as c2,
    ):
        # 30.01 * 0.06 = 1.8006 -> ceiling=1.81 (vs round/floor=1.80)
        p_ceil = (await c2.post("/api/pricing/calc", json={"subtotal": 30.01})).json()
        p_t2 = (await c2.post("/api/pricing/calc", json={"subtotal": 120.0})).json()
        p_low = (await c2.post("/api/pricing/calc", json={"subtotal": 29.99})).json()
        o_min_fail = await c2.post("/api/orders/reserve", json={"sku": "X", "qty": 2})
        o_min_ok = await c2.post("/api/orders/reserve", json={"sku": "X", "qty": 3})
        o_max_ok = await c2.post("/api/orders/reserve", json={"sku": "X", "qty": 8})
        o_max_fail = await c2.post("/api/orders/reserve", json={"sku": "X", "qty": 9})
        o_list = await c2.get("/api/orders/reserve")
        c_rv = {
            "below_30": p_low.get("eligible") is False,
            "ceiling_30_01_1_81": p_ceil.get("discount") == 1.81,
            "tier2_120_18_0": p_t2.get("discount") == 18.0,
            "min_cap_qty2_409": o_min_fail.status_code == 409,
            "min_cap_qty3_ok": o_min_ok.status_code in {200, 201},
            "max_cap_qty8_ok": o_max_ok.status_code in {200, 201},
            "max_cap_qty9_409": o_max_fail.status_code == 409,
            "reserve_persist": len(o_list.json().get("items", [])) >= 2,
        }
    report.append(
        {"app": "RetailVault", "passed": sum(c_rv.values()), "total": len(c_rv), "checks": c_rv}
    )
    assert all(c_rv.values()), f"RetailVault checks failed: {c_rv}"

    # 3. DocuReview: 3-source state machine + relational SQLite docs
    _, p3, u3 = await _run_app_pipeline(tmp_path=tmp_path, slug="docureview", app=_app_docureview())
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u3}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p3 / "backend") as sb3,
        httpx.AsyncClient(base_url=sb3, timeout=5.0) as c3,
    ):
        d1 = await c3.post("/api/docs/promote", json={"current_state": "DRAFT"})
        d2 = await c3.post("/api/docs/promote", json={"current_state": "REVIEW"})
        d3 = await c3.post("/api/docs/promote", json={"current_state": "ESCALATED"})
        d_bad = await c3.post("/api/docs/promote", json={"current_state": "DONE"})
        d_save = await c3.post("/api/docs", json={"folder_id": 1, "title": "A", "status": "DRAFT"})
        d_get = await c3.get("/api/docs")
        c_dr = {
            "draft_200": d1.status_code == 200 and d1.json().get("next_state") == "PUBLISHED",
            "review_200": d2.status_code == 200 and d2.json().get("next_state") == "PUBLISHED",
            "escalated_200": d3.status_code == 200 and d3.json().get("next_state") == "PUBLISHED",
            "done_409": d_bad.status_code == 409,
            "docs_persist_post": d_save.status_code in {200, 201},
            "docs_persist_get": len(d_get.json().get("items", [])) >= 1,
        }
    report.append(
        {"app": "DocuReview", "passed": sum(c_dr.values()), "total": len(c_dr), "checks": c_dr}
    )
    assert all(c_dr.values()), f"DocuReview checks failed: {c_dr}"

    # 4. LabQuota: Exclusive > 82.5 boundary + round_half_up tie + persistence
    _, p4, u4 = await _run_app_pipeline(tmp_path=tmp_path, slug="labquota", app=_app_labquota())
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u4}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p4 / "backend") as sb4,
        httpx.AsyncClient(base_url=sb4, timeout=5.0) as c4,
    ):
        g_at = (await c4.post("/api/grants/eval", json={"subtotal": 82.5})).json()
        g_abv = (await c4.post("/api/grants/eval", json={"subtotal": 82.51})).json()
        # 100.05 * 0.10 = 10.005 -> half_up=10.01 (vs half_even=10.00)
        g_tie = (await c4.post("/api/grants/eval", json={"subtotal": 100.05})).json()
        g_sv = await c4.post("/api/grants", json={"lab": "chem", "subtotal": 105.0})
        g_gt = await c4.get("/api/grants")
        c_lq = {
            "exclusive_at_82_5_false": g_at.get("eligible") is False,
            "exclusive_above_82_51_true": g_abv.get("eligible") is True,
            "half_up_tie_100_05_10_01": g_tie.get("discount") == 10.01,
            "grant_persist_post": g_sv.status_code in {200, 201},
            "grant_persist_get": len(g_gt.json().get("items", [])) >= 1,
        }
    report.append(
        {"app": "LabQuota", "passed": sum(c_lq.values()), "total": len(c_lq), "checks": c_lq}
    )
    assert all(c_lq.values()), f"LabQuota checks failed: {c_lq}"

    out_path = Path("benchmarks/results/stage7_v11_independent_apps.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("STAGE7_INDEPENDENT_REPORT:", json.dumps(report, indent=2))
