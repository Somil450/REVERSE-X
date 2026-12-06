"""Final live validation against 5 independently authored unseen applications (Items 7-12)."""

import asyncio
import json
import math
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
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
    raise RuntimeError(f"Unseen target failed to start on {url}")


# --- 1. TicketBox: Piecewise tiered discount (floor_2dp) + persisted seat hold cap [2..6] ---
def _app_ticketbox() -> FastAPI:
    app = FastAPI(title="TicketBox Independent")
    holds: list[dict[str, Any]] = []

    class TicketQuote(BaseModel):
        subtotal: float
        qty: int = 1

    class SeatHold(BaseModel):
        event_code: str
        qty: int

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>TicketBox</h1><a href="/events">Events</a>
        <button id="b-q" onclick="q()">Estimate Group Total</button>
        <button id="b-h" onclick="h()">Hold Seats</button>
        <script>
          async function q() {
            await fetch('/api/tickets/quote', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({subtotal: 30, qty: 2})});
          }
          async function h() {
            await fetch('/api/tickets/hold', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({event_code: 'CONF-2026', qty: 3})});
            await fetch('/api/tickets/hold');
          }
        </script></body></html>"""

    @app.get("/events", response_class=HTMLResponse)
    def events() -> str:
        return "<html><body><h2>Upcoming Events</h2></body></html>"

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "ticketbox"}

    @app.post("/api/tickets/quote")
    def quote(p: TicketQuote) -> dict[str, Any]:
        rate = 0.18 if p.subtotal >= 135.0 else (0.05 if p.subtotal >= 45.0 else 0.0)
        disc = math.floor(p.subtotal * rate * 100.0) / 100.0
        return {"discount": disc, "total": round(p.subtotal - disc, 2), "eligible": rate > 0}

    @app.post("/api/tickets/hold")
    def hold(p: SeatHold) -> dict[str, Any]:
        if p.qty < 2 or p.qty > 6:
            raise HTTPException(status_code=409, detail="Seat hold requires 2..6 seats")
        rec = {"id": len(holds) + 1, "event_code": p.event_code, "qty": p.qty}
        holds.append(rec)
        return rec

    @app.get("/api/tickets/hold")
    def list_holds() -> dict[str, Any]:
        return {"items": list(holds)}

    return app


# --- 2. MediSlot: Relational SQLite patients -> appointments + threshold copay waiver ---
def _app_medislot() -> FastAPI:
    app = FastAPI(title="MediSlot Independent")
    db_path = Path(tempfile.mkdtemp(prefix="rx_val_medi_")) / "clinic_private.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE patients (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute(
            "CREATE TABLE visits (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "patient_id INTEGER, clinic TEXT, subtotal REAL, "
            "FOREIGN KEY(patient_id) REFERENCES patients(id))"
        )
        conn.execute("INSERT INTO patients VALUES (1, 'Alice'), (2, 'Bob')")
        conn.commit()

    class VisitReq(BaseModel):
        patient_id: int = 1
        clinic: str = "general"
        subtotal: float = 50.0

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>MediSlot</h1><a href="/clinics">Clinics</a>
        <button id="b-v" onclick="book()">Book Visit</button>
        <button id="b-w" onclick="waiver()">Check Insurance Rebate</button>
        <script>
          async function book() {
            await fetch('/api/visits', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({patient_id: 1, clinic: 'dental', subtotal: 45.0})});
            await fetch('/api/visits');
          }
          async function waiver() {
            await fetch('/api/insurance/quote', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({patient_id: 1, clinic: 'dental', subtotal: 45.0})});
          }
        </script></body></html>"""

    @app.get("/clinics", response_class=HTMLResponse)
    def clinics() -> str:
        return "<html><body><h2>Clinics</h2></body></html>"

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "medislot"}

    @app.post("/api/insurance/quote")
    def insurance_quote(p: VisitReq) -> dict[str, Any]:
        # Unseen inclusive boundary >= 98.0 with $14.50 fixed rebate
        eligible = p.subtotal >= 98.0
        disc = 14.5 if eligible else 0.0
        return {
            "discount": disc,
            "total": round(max(0.0, p.subtotal - disc), 2),
            "eligible": eligible,
        }

    @app.post("/api/visits")
    def create_visit(p: VisitReq) -> dict[str, Any]:
        with sqlite3.connect(db_path) as conn:
            cur = conn.execute(
                "INSERT INTO visits(patient_id, clinic, subtotal) VALUES (?, ?, ?)",
                (p.patient_id, p.clinic, p.subtotal),
            )
            conn.commit()
            vid = cur.lastrowid
        return {"id": vid, "patient_id": p.patient_id, "clinic": p.clinic, "subtotal": p.subtotal}

    @app.get("/api/visits")
    def list_visits() -> dict[str, Any]:
        with sqlite3.connect(db_path) as conn:
            rows = conn.execute("SELECT id, patient_id, clinic, subtotal FROM visits").fetchall()
        return {
            "items": [
                {"id": r[0], "patient_id": r[1], "clinic": r[2], "subtotal": r[3]} for r in rows
            ]
        }

    return app


# --- 3. CloudQuota: Multi-step state workflow + async queue job pipeline ---
def _app_cloudquota() -> FastAPI:
    app = FastAPI(title="CloudQuota Independent")
    jobs: dict[str, str] = {}
    q: asyncio.Queue[str] = asyncio.Queue()

    async def _runner() -> None:
        while not q.empty():
            jid = await q.get()
            await asyncio.sleep(0.005)
            jobs[jid] = "READY"
            q.task_done()

    class StageReq(BaseModel):
        current_state: str

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>CloudQuota</h1>
        <button id="b-p" onclick="prog()">Promote Quota</button>
        <button id="b-j" onclick="sub()">Submit Allocation</button>
        <script>
          async function prog() {
            await fetch('/api/quota/promote', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({current_state: 'IN_PROGRESS'})});
          }
          async function sub() {
            await fetch('/api/allocations', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({region: 'us-east'})});
            await fetch('/api/allocations');
          }
        </script></body></html>"""

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "cloudquota"}

    @app.post("/api/quota/promote")
    def promote(p: StageReq) -> dict[str, Any]:
        if p.current_state not in {"IN_PROGRESS", "REVIEW"}:
            raise HTTPException(status_code=409, detail="Promotion blocked")
        return {"accepted": True, "next_state": "DONE", "status_code": 200}

    @app.post("/api/allocations")
    async def submit_alloc(payload: dict[str, Any]) -> dict[str, Any]:
        jid = f"al_{len(jobs) + 1}"
        jobs[jid] = "QUEUED"
        await q.put(jid)
        asyncio.create_task(_runner())
        return {"id": jid, "region": payload.get("region", "us-east"), "status": "QUEUED"}

    @app.get("/api/allocations")
    def list_allocs() -> dict[str, Any]:
        return {"items": [{"id": k, "status": v} for k, v in jobs.items()]}

    return app


# --- 4. FinSplit: Exclusive continuous boundary (> 92.5) + transfer ledger ---
def _app_finsplit() -> FastAPI:
    app = FastAPI(title="FinSplit Independent")
    transfers: list[dict[str, Any]] = []

    class TransferIn(BaseModel):
        subtotal: float
        currency: str = "USD"

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>FinSplit</h1>
        <button id="b-f" onclick="fee()">Compute Rebate</button>
        <button id="b-t" onclick="tx()">Record Transfer</button>
        <script>
          async function fee() {
            await fetch('/api/transfers/rebate', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({subtotal: 30.0, currency: 'USD'})});
          }
          async function tx() {
            await fetch('/api/transfers', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({subtotal: 30.0, currency: 'USD'})});
            await fetch('/api/transfers');
          }
        </script></body></html>"""

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "finsplit"}

    @app.post("/api/transfers/rebate")
    def rebate(p: TransferIn) -> dict[str, Any]:
        eligible = p.subtotal > 92.5
        disc = round(p.subtotal * 0.11, 2) if eligible else 0.0
        return {"discount": disc, "total": round(p.subtotal - disc, 2), "eligible": eligible}

    @app.post("/api/transfers")
    def add_tx(p: TransferIn) -> dict[str, Any]:
        rec = {"id": len(transfers) + 1, "subtotal": p.subtotal, "currency": p.currency}
        transfers.append(rec)
        return rec

    @app.get("/api/transfers")
    def list_tx() -> dict[str, Any]:
        return {"items": list(transfers)}

    return app


# --- 5. ParcelMesh: Coupled multi-field rule (zone + weight non-monotone parity) ---
# Deliberately includes unsupported multi-feature coupled logic to test honest failure / IRUnknown
def _app_parcelmesh() -> FastAPI:
    app = FastAPI(title="ParcelMesh Independent")

    class ParcelIn(BaseModel):
        zone: str = "domestic"
        weight_kg: int = 2
        subtotal: float = 40.0

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return """<!doctype html><html><body>
        <h1>ParcelMesh</h1>
        <button id="b-m" onclick="ship()">Rate Shipment</button>
        <script>
          async function ship() {
            await fetch('/api/parcels/rate', {method:'POST',
              headers:{'Content-Type':'application/json'},
              body: JSON.stringify({zone: 'domestic', weight_kg: 2, subtotal: 40.0})});
          }
        </script></body></html>"""

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": "parcelmesh"}

    @app.post("/api/parcels/rate")
    def rate_parcel(p: ParcelIn) -> dict[str, Any]:
        # Intentionally coupled rule NOT modeled by scalar 1D discount inducer:
        # surcharge applies ONLY if zone == 'intl' AND (weight_kg % 2 == 1) AND subtotal < 100
        surcharge = (
            18.0 if (p.zone == "intl" and p.weight_kg % 2 == 1 and p.subtotal < 100) else 0.0
        )
        return {"surcharge": surcharge, "total": round(p.subtotal + surcharge, 2)}

    return app


async def _run_single_validation(
    *, tmp_path: Path, slug: str, app: FastAPI
) -> tuple[dict[str, Any], Path, str]:
    target_url, orig_srv, orig_th = _boot_uvicorn(app, "/api/ping")
    db_file = tmp_path / f"{slug}.db"
    # Run purely with llm_provider="mock" in no-LLM-assistance deterministic mode
    # (zero LLM calls pretending to guess rules — strictly Playwright + SCARE/inducer/Z3/binary)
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
    api_app = create_app(cfg, db_manager=db_mgr)
    try:
        with TestClient(api_app) as client:
            proj = client.post(
                "/api/v1/projects",
                json={
                    "name": f"Val-{slug}",
                    "target_url": target_url,
                    "scope_policy": {
                        "allowed_domains": ["127.0.0.1"],
                        "allow_local_benchmark": True,
                        "require_approval_for_destructive": False,
                        "max_pages": 4,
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
            zpath = tmp_path / f"{slug}.zip"
            zpath.write_bytes(exp.content)
            with zipfile.ZipFile(zpath) as zf:
                assert "backend/main.py" in set(zf.namelist())
                assert "frontend/src/App.tsx" in set(zf.namelist())
                assert "tests/test_generated_api.py" in set(zf.namelist())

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
                check=False,
            )
            assert gen_test.returncode == 0
            return ws, pdir, target_url
    finally:
        await db_mgr.dispose()
        orig_srv.should_exit = True
        orig_th.join(timeout=5.0)


@pytest.mark.asyncio
async def test_final_five_independent_apps_and_honest_failure_reporting(tmp_path: Path) -> None:
    report: list[dict[str, Any]] = []

    # 1. TicketBox (2-tier floor_2dp + seat hold range [2..6])
    ws1, p1, u1 = await _run_single_validation(
        tmp_path=tmp_path, slug="ticketbox", app=_app_ticketbox()
    )
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u1}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p1 / "backend") as sb1,
        httpx.AsyncClient(base_url=sb1, timeout=5.0) as c1,
    ):
        t_cases = {
            "quote_below_44.99": (await c1.post("/api/tickets/quote", json={"subtotal": 44.99}))
            .json()
            .get("eligible")
            is False,
            "quote_edge_45.0_2.25": (await c1.post("/api/tickets/quote", json={"subtotal": 45.0}))
            .json()
            .get("discount")
            == 2.25,
            "quote_floor_134.99_6.74": (
                await c1.post("/api/tickets/quote", json={"subtotal": 134.99})
            )
            .json()
            .get("discount")
            == 6.74,
            "quote_tier2_135.0_24.3": (
                await c1.post("/api/tickets/quote", json={"subtotal": 135.0})
            )
            .json()
            .get("discount")
            == 24.3,
            "hold_min_qty_1_409": (
                await c1.post("/api/tickets/hold", json={"event_code": "C1", "qty": 1})
            ).status_code
            == 409,
            "hold_ok_qty_4": (
                await c1.post("/api/tickets/hold", json={"event_code": "C1", "qty": 4})
            ).status_code
            in {200, 201},
            "hold_max_qty_7_409": (
                await c1.post("/api/tickets/hold", json={"event_code": "C1", "qty": 7})
            ).status_code
            == 409,
            "hold_persist_get": len((await c1.get("/api/tickets/hold")).json().get("items", []))
            >= 1,
        }
    report.append(
        {
            "app": "TicketBox",
            "passed": sum(1 for v in t_cases.values() if v),
            "total": len(t_cases),
            "checks": t_cases,
            "rules": [r["predicate_expr"] for r in ws1["behavioral_ir"]["rules"]],
            "unknowns": len(ws1["behavioral_ir"].get("unknowns", [])),
        }
    )

    # 2. MediSlot (SQLite relational visits + >=98.0 fixed $14.50 rebate)
    ws2, p2, u2 = await _run_single_validation(
        tmp_path=tmp_path, slug="medislot", app=_app_medislot()
    )
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u2}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p2 / "backend") as sb2,
        httpx.AsyncClient(base_url=sb2, timeout=5.0) as c2,
    ):
        m_cases = {
            "rebate_below_97.99": (
                await c2.post(
                    "/api/insurance/quote",
                    json={"patient_id": 1, "clinic": "dental", "subtotal": 97.99},
                )
            )
            .json()
            .get("eligible")
            is False,
            "rebate_edge_98.0_14.5": (
                await c2.post(
                    "/api/insurance/quote",
                    json={"patient_id": 1, "clinic": "dental", "subtotal": 98.0},
                )
            )
            .json()
            .get("discount")
            == 14.5,
            "visit_persist_post": (
                await c2.post(
                    "/api/visits", json={"patient_id": 2, "clinic": "cardio", "subtotal": 80.0}
                )
            ).status_code
            in {200, 201},
            "visit_persist_get": len((await c2.get("/api/visits")).json().get("items", [])) >= 1,
        }
    report.append(
        {
            "app": "MediSlot",
            "passed": sum(1 for v in m_cases.values() if v),
            "total": len(m_cases),
            "checks": m_cases,
            "rules": [r["predicate_expr"] for r in ws2["behavioral_ir"]["rules"]],
            "unknowns": len(ws2["behavioral_ir"].get("unknowns", [])),
        }
    )

    # 3. CloudQuota (Multi-step state machine + async job queue)
    ws3, p3, u3 = await _run_single_validation(
        tmp_path=tmp_path, slug="cloudquota", app=_app_cloudquota()
    )
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u3}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p3 / "backend") as sb3,
        httpx.AsyncClient(base_url=sb3, timeout=5.0) as c3,
    ):
        q_cases = {
            "promote_in_progress_200": (
                await c3.post("/api/quota/promote", json={"current_state": "IN_PROGRESS"})
            ).status_code
            == 200,
            "promote_review_200": (
                await c3.post("/api/quota/promote", json={"current_state": "REVIEW"})
            ).status_code
            == 200,
            "promote_draft_409": (
                await c3.post("/api/quota/promote", json={"current_state": "DRAFT"})
            ).status_code
            == 409,
            "alloc_submit_post": (
                await c3.post("/api/allocations", json={"region": "eu-west"})
            ).status_code
            in {200, 201},
            "alloc_list_get": len((await c3.get("/api/allocations")).json().get("items", [])) >= 1,
        }
    report.append(
        {
            "app": "CloudQuota",
            "passed": sum(1 for v in q_cases.values() if v),
            "total": len(q_cases),
            "checks": q_cases,
            "rules": [r["predicate_expr"] for r in ws3["behavioral_ir"]["rules"]],
            "unknowns": len(ws3["behavioral_ir"].get("unknowns", [])),
        }
    )

    # 4. FinSplit (Exclusive > 92.5 + transfer persistence)
    ws4, p4, u4 = await _run_single_validation(
        tmp_path=tmp_path, slug="finsplit", app=_app_finsplit()
    )
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u4}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p4 / "backend") as sb4,
        httpx.AsyncClient(base_url=sb4, timeout=5.0) as c4,
    ):
        f_cases = {
            "rebate_exclusive_at_92.5_false": (
                await c4.post("/api/transfers/rebate", json={"subtotal": 92.5, "currency": "USD"})
            )
            .json()
            .get("eligible")
            is False,
            "rebate_above_92.51_true": (
                await c4.post("/api/transfers/rebate", json={"subtotal": 92.51, "currency": "USD"})
            )
            .json()
            .get("eligible")
            is True,
            "transfer_persist_post": (
                await c4.post("/api/transfers", json={"subtotal": 120.0, "currency": "EUR"})
            ).status_code
            in {200, 201},
            "transfer_persist_get": len((await c4.get("/api/transfers")).json().get("items", []))
            >= 1,
        }
    report.append(
        {
            "app": "FinSplit",
            "passed": sum(1 for v in f_cases.values() if v),
            "total": len(f_cases),
            "checks": f_cases,
            "rules": [r["predicate_expr"] for r in ws4["behavioral_ir"]["rules"]],
            "unknowns": len(ws4["behavioral_ir"].get("unknowns", [])),
        }
    )

    # 5. ParcelMesh (Coupled multi-var non-monotone parity rule -> exposes unsupported scope limit)
    ws5, p5, u5 = await _run_single_validation(
        tmp_path=tmp_path, slug="parcelmesh", app=_app_parcelmesh()
    )
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{u5}/api/ping", timeout=1.0)
    async with (
        IsolatedSandboxRunner().run_backend(p5 / "backend") as sb5,
        httpx.AsyncClient(base_url=sb5, timeout=5.0) as c5,
    ):
        # Held-out test measuring whether ALL 3 coupled predicates hold:
        # zone == 'intl' AND weight_kg % 2 == 1 AND subtotal < 100
        r_intl_odd = await c5.post(
            "/api/parcels/rate", json={"zone": "intl", "weight_kg": 3, "subtotal": 50.0}
        )
        r_intl_odd_hi = await c5.post(
            "/api/parcels/rate", json={"zone": "intl", "weight_kg": 3, "subtotal": 120.0}
        )
        r_intl_even = await c5.post(
            "/api/parcels/rate", json={"zone": "intl", "weight_kg": 4, "subtotal": 50.0}
        )
        r_dom = await c5.post(
            "/api/parcels/rate", json={"zone": "domestic", "weight_kg": 3, "subtotal": 50.0}
        )
        learned_coupled = (
            r_intl_odd.status_code == 200
            and r_intl_odd.json().get("surcharge") == 18.0
            and r_intl_odd_hi.json().get("surcharge", -1.0) == 0.0
            and r_intl_even.json().get("surcharge", -1.0) == 0.0
            and r_dom.json().get("surcharge", -1.0) == 0.0
        )
    report.append(
        {
            "app": "ParcelMesh",
            "coupled_rule_reconstructed": learned_coupled,
            "unknowns": len(ws5["behavioral_ir"].get("unknowns", [])),
            "rules": [r["predicate_expr"] for r in ws5["behavioral_ir"]["rules"]],
            "note": (
                "Honest scope boundary: 3-way coupled string/modulo/threshold rule is outside "
                "1D scalar induction."
            ),
        }
    )

    out_path = Path("benchmarks/results/live_five_apps_validation.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("FIVE_APP_REPORT:", json.dumps(report, indent=2))
