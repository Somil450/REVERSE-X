"""Held-out ReverseBench `eval` split (6 isolated applications never imported by `core/`)."""

import asyncio
import sqlite3
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from core.domain.scare import CandidateExperiment, ExecutableRuleSpec
from core.domain.verification import DifferentialTrace, TraceStep

SplitKind = Literal["dev", "val", "eval"]


@dataclass
class BenchmarkAppSpec:
    """Self-contained specification of a controlled ReverseBench application."""

    app_id: str
    name: str
    split: SplitKind
    domain_hint: str
    complexity: str
    endpoint_path: str
    schema_family: Literal["pricing", "capacity", "state", "constraint"]
    features: list[str]
    seed_inputs: list[dict[str, Any]]
    ground_truth_rule: ExecutableRuleSpec
    held_out_traces: list[DifferentialTrace]
    candidate_probes: list[CandidateExperiment]
    create_app: Callable[[], FastAPI]
    stateful_check: Callable[[Any], bool] | None = None
    domain_states: list[str] = field(default_factory=list)


class EvalPayload(BaseModel):
    subtotal: float = 0.0
    amount: float = 0.0
    qty: int = 1
    current_state: str = ""
    role: str = "member"
    session_id: str = "s1"
    client_id: int = 1


def _neutral_probes(endpoint: str, inputs_list: list[dict[str, Any]]) -> list[CandidateExperiment]:
    return [
        CandidateExperiment(
            target_endpoint_or_control=f"POST {endpoint}",
            method="POST",
            inputs=inp,
            semantic_relevance=0.5,
        )
        for inp in inputs_list
    ]


def _make_stateless_rule_app(title: str, endpoint: str, rule: ExecutableRuleSpec) -> FastAPI:
    from core.hypotheses.executable import predict_rule_output

    app = FastAPI(title=title)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/__bench/reset")
    def reset() -> dict[str, str]:
        return {"reset": "ok"}

    @app.post(endpoint)
    def handle(payload: EvalPayload) -> dict[str, Any]:
        out = predict_rule_output(rule, payload.model_dump())
        if int(out.get("status_code", 200)) >= 400:
            raise HTTPException(status_code=409, detail="Constraint rejected")
        return out

    return app


def _make_invoice_db_app() -> FastAPI:
    """Held-out relational SQLite FK app: clients -> invoices -> payments."""
    app = FastAPI(title="InvoiceDB")
    db_file = Path(tempfile.mkdtemp(prefix="rx_eval_inv_")) / "invoice.db"

    def _init_db() -> None:
        with sqlite3.connect(db_file) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS clients (id INTEGER PRIMARY KEY, tier TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS payments ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER NOT NULL, "
                "amount REAL NOT NULL, qty INTEGER NOT NULL, "
                "FOREIGN KEY(client_id) REFERENCES clients(id))"
            )
            conn.execute("DELETE FROM payments")
            conn.execute("DELETE FROM clients")
            conn.execute("INSERT INTO clients(id, tier) VALUES (1, 'standard'), (2, 'enterprise')")
            conn.commit()

    _init_db()

    @app.post("/__bench/reset")
    def reset() -> dict[str, str]:
        _init_db()
        return {"reset": "ok"}

    @app.post("/api/clients")
    def create_client(payload: dict[str, Any]) -> dict[str, Any]:
        cid = int(payload.get("client_id", 10))
        tier = str(payload.get("tier", "standard"))
        with sqlite3.connect(db_file) as conn:
            conn.execute("INSERT OR REPLACE INTO clients(id, tier) VALUES (?, ?)", (cid, tier))
            conn.commit()
        return {"client_id": cid, "tier": tier}

    @app.post("/api/invoices/pay")
    def pay_invoice(payload: EvalPayload) -> dict[str, Any]:
        # Unseen held-out rule: amount >= 10 and qty <= 8
        if payload.amount < 10.0 or payload.qty < 1 or payload.qty > 8:
            raise HTTPException(status_code=409, detail="Invoice payment rejected")
        with sqlite3.connect(db_file) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            row = conn.execute(
                "SELECT id FROM clients WHERE id = ?", (payload.client_id,)
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=409, detail="Missing relational client FK")
            conn.execute(
                "INSERT INTO payments(client_id, amount, qty) VALUES (?, ?, ?)",
                (payload.client_id, payload.amount, payload.qty),
            )
            conn.commit()
            cnt = conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]
        return {"accepted": True, "status_code": 200, "payment_count": cnt}

    @app.get("/api/invoices/count")
    def invoice_count() -> dict[str, int]:
        with sqlite3.connect(db_file) as conn:
            cnt = int(conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0])
        return {"count": cnt}

    return app


def _make_webhook_relay_app() -> FastAPI:
    """Held-out async event dispatcher with background asyncio queue + RBAC/retry cap."""
    app = FastAPI(title="WebhookRelay")
    jobs: dict[str, str] = {}
    queue: asyncio.Queue[str] = asyncio.Queue()

    async def _worker() -> None:
        while not queue.empty():
            jid = await queue.get()
            await asyncio.sleep(0.005)
            jobs[jid] = "DELIVERED"
            queue.task_done()

    @app.post("/__bench/reset")
    def reset() -> dict[str, str]:
        jobs.clear()
        return {"reset": "ok"}

    @app.post("/api/webhooks/dispatch")
    async def dispatch(payload: EvalPayload) -> dict[str, Any]:
        # Unseen constraint: role in ['service', 'admin'] and 1 <= qty <= 5
        if payload.role not in {"service", "admin"} or payload.qty < 1 or payload.qty > 5:
            raise HTTPException(status_code=409, detail="Webhook policy rejected")
        jid = f"wh_{len(jobs) + 1}"
        jobs[jid] = "QUEUED"
        await queue.put(jid)
        asyncio.create_task(_worker())
        return {"accepted": True, "status_code": 200, "job_id": jid, "state": "QUEUED"}

    @app.get("/api/webhooks/{job_id}")
    async def status(job_id: str) -> dict[str, str]:
        await asyncio.sleep(0.015)
        if job_id not in jobs:
            raise HTTPException(status_code=404, detail="Not found")
        return {"job_id": job_id, "state": jobs[job_id]}

    return app


def _make_vault_concurrent_app() -> FastAPI:
    """Held-out concurrent-session + role-gated vault withdrawal app."""
    app = FastAPI(title="VaultConcurrent")
    active_sessions: dict[str, int] = {}

    @app.post("/__bench/reset")
    def reset() -> dict[str, str]:
        active_sessions.clear()
        return {"reset": "ok"}

    @app.post("/api/vault/release")
    def release(payload: EvalPayload) -> dict[str, Any]:
        # Unseen rule: role in ['treasurer', 'admin'] and amount <= 200
        if (
            payload.role not in {"treasurer", "admin"}
            or payload.amount <= 0
            or payload.amount > 200
        ):
            raise HTTPException(status_code=409, detail="Vault release denied")
        active_sessions[payload.session_id] = active_sessions.get(payload.session_id, 0) + 1
        return {
            "accepted": True,
            "status_code": 200,
            "session_ops": active_sessions[payload.session_id],
        }

    return app


def _pricing_eval_traces(ep: str) -> list[DifferentialTrace]:
    return [
        DifferentialTrace(
            name="pricing_eval",
            steps=[
                TraceStep(method="POST", path=ep, payload={"subtotal": v})
                for v in (0, 25, 50, 75, 100, 140)
            ],
        )
    ]


def _cap_eval_traces(ep: str) -> list[DifferentialTrace]:
    return [
        DifferentialTrace(
            name="cap_eval",
            steps=[
                TraceStep(method="POST", path=ep, payload={"qty": q})
                for q in (1, 3, 7, 8, 12, 13, 18)
            ],
        )
    ]


def _check_invoice_db_stateful(client: Any) -> bool:
    r0 = client.post("/api/clients", json={"client_id": 99, "tier": "vip"})
    r1 = client.post("/api/invoices/pay", json={"client_id": 99, "amount": 50.0, "qty": 4})
    r2 = client.get("/api/invoices/count")
    return bool(r0.status_code == 200 and r1.status_code == 200 and r2.json().get("count", 0) >= 1)


def _check_webhook_async(client: Any) -> bool:
    r1 = client.post("/api/webhooks/dispatch", json={"role": "service", "qty": 3})
    if r1.status_code != 200:
        return False
    jid = r1.json().get("job_id")
    r2 = client.get(f"/api/webhooks/{jid}")
    return r2.status_code == 200 and r2.json().get("state") in {"QUEUED", "DELIVERED"}


def get_eval_catalog() -> list[BenchmarkAppSpec]:
    """Return the 6 strictly isolated held-out `eval` applications."""
    room_rule = ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 7})
    sub_rule = ExecutableRuleSpec(
        rule_kind="threshold_discount", params={"min_spend": 75.0, "rate": 0.14}
    )
    ledger_rule = ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 12})
    invoice_rule = ExecutableRuleSpec(
        rule_kind="constraint_guard", expression="amount >= 10 and 1 <= qty <= 8"
    )
    webhook_rule = ExecutableRuleSpec(
        rule_kind="constraint_guard",
        expression="role in ['service', 'admin'] and 1 <= qty <= 5",
    )
    vault_rule = ExecutableRuleSpec(
        rule_kind="constraint_guard",
        expression="role in ['treasurer', 'admin'] and 0 < amount <= 200",
    )

    return [
        BenchmarkAppSpec(
            app_id="room_reserve",
            name="RoomReserve",
            split="eval",
            domain_hint="hotel booking stay nights limit",
            complexity="medium",
            endpoint_path="/api/rooms/book",
            schema_family="capacity",
            features=["complex_constraints"],
            seed_inputs=[{"qty": 1}, {"qty": 20}],
            ground_truth_rule=room_rule,
            held_out_traces=_cap_eval_traces("/api/rooms/book"),
            candidate_probes=_neutral_probes(
                "/api/rooms/book", [{"qty": q} for q in (2, 4, 6, 7, 8, 10, 12, 16)]
            ),
            create_app=lambda: _make_stateless_rule_app(
                "RoomReserve", "/api/rooms/book", room_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="sub_cycle",
            name="SubCycle",
            split="eval",
            domain_hint="unseen subscription threshold billing",
            complexity="medium",
            endpoint_path="/api/subscription/quote",
            schema_family="pricing",
            features=["complex_constraints"],
            seed_inputs=[{"subtotal": 20.0}, {"subtotal": 100.0}],
            ground_truth_rule=sub_rule,
            held_out_traces=_pricing_eval_traces("/api/subscription/quote"),
            candidate_probes=_neutral_probes(
                "/api/subscription/quote",
                [{"subtotal": v} for v in (10, 30, 50, 75, 90, 120, 150, 180)],
            ),
            create_app=lambda: _make_stateless_rule_app(
                "SubCycle", "/api/subscription/quote", sub_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="ledger_sim",
            name="LedgerSim",
            split="eval",
            domain_hint="unseen synthetic transfer limit",
            complexity="high",
            endpoint_path="/api/ledger/transfer",
            schema_family="capacity",
            features=["complex_constraints"],
            seed_inputs=[{"qty": 2}, {"qty": 20}],
            ground_truth_rule=ledger_rule,
            held_out_traces=_cap_eval_traces("/api/ledger/transfer"),
            candidate_probes=_neutral_probes(
                "/api/ledger/transfer", [{"qty": q} for q in (3, 5, 8, 10, 12, 13, 15, 18)]
            ),
            create_app=lambda: _make_stateless_rule_app(
                "LedgerSim", "/api/ledger/transfer", ledger_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="invoice_db",
            name="InvoiceDB",
            split="eval",
            domain_hint="persistent relational sqlite client invoice payments",
            complexity="high",
            endpoint_path="/api/invoices/pay",
            schema_family="constraint",
            features=["persistent_state", "relational_data", "multi_endpoint"],
            seed_inputs=[
                {"client_id": 1, "amount": 50.0, "qty": 2},
                {"client_id": 1, "amount": 5.0, "qty": 2},
            ],
            ground_truth_rule=invoice_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="invoice_eval",
                    steps=[
                        TraceStep(
                            method="POST",
                            path="/api/invoices/pay",
                            payload={"client_id": 1, "amount": a, "qty": q},
                        )
                        for a, q in (
                            (5.0, 2),
                            (10.0, 4),
                            (25.0, 8),
                            (25.0, 9),
                            (100.0, 3),
                        )
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/invoices/pay",
                [
                    {"client_id": 1, "amount": 10.0, "qty": 2},
                    {"client_id": 1, "amount": 25.0, "qty": 6},
                    {"client_id": 1, "amount": 25.0, "qty": 8},
                    {"client_id": 1, "amount": 25.0, "qty": 9},
                    {"client_id": 1, "amount": 25.0, "qty": 12},
                    {"client_id": 1, "amount": 5.0, "qty": 10},
                ],
            ),
            create_app=_make_invoice_db_app,
            stateful_check=_check_invoice_db_stateful,
        ),
        BenchmarkAppSpec(
            app_id="webhook_relay",
            name="WebhookRelay",
            split="eval",
            domain_hint="asynchronous webhook queue delivery with rbac retry limit",
            complexity="high",
            endpoint_path="/api/webhooks/dispatch",
            schema_family="constraint",
            features=["async_events", "role_dependent", "multi_endpoint"],
            seed_inputs=[
                {"role": "service", "qty": 2},
                {"role": "guest", "qty": 2},
            ],
            ground_truth_rule=webhook_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="webhook_eval",
                    steps=[
                        TraceStep(
                            method="POST",
                            path="/api/webhooks/dispatch",
                            payload={"role": r, "qty": q},
                        )
                        for r, q in (
                            ("service", 1),
                            ("admin", 5),
                            ("service", 6),
                            ("member", 2),
                            ("guest", 1),
                        )
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/webhooks/dispatch",
                [
                    {"role": "admin", "qty": 3},
                    {"role": "admin", "qty": 5},
                    {"role": "service", "qty": 6},
                    {"role": "member", "qty": 2},
                    {"role": "manager", "qty": 2},
                    {"role": "treasurer", "qty": 2},
                ],
            ),
            create_app=_make_webhook_relay_app,
            stateful_check=_check_webhook_async,
        ),
        BenchmarkAppSpec(
            app_id="vault_concurrent",
            name="VaultConcurrent",
            split="eval",
            domain_hint="concurrent session role-gated vault withdrawal",
            complexity="high",
            endpoint_path="/api/vault/release",
            schema_family="constraint",
            features=["concurrent_sessions", "role_dependent", "persistent_state"],
            seed_inputs=[
                {"role": "treasurer", "amount": 100.0, "session_id": "s1"},
                {"role": "guest", "amount": 100.0, "session_id": "s2"},
            ],
            ground_truth_rule=vault_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="vault_eval",
                    steps=[
                        TraceStep(
                            method="POST",
                            path="/api/vault/release",
                            payload={"role": r, "amount": a, "session_id": sid},
                        )
                        for r, a, sid in (
                            ("treasurer", 150.0, "s1"),
                            ("admin", 200.0, "s2"),
                            ("treasurer", 250.0, "s3"),
                            ("member", 50.0, "s1"),
                            ("manager", 50.0, "s2"),
                        )
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/vault/release",
                [
                    {"role": "admin", "amount": 100.0, "session_id": "s2"},
                    {"role": "treasurer", "amount": 200.0, "session_id": "s1"},
                    {"role": "treasurer", "amount": 250.0, "session_id": "s1"},
                    {"role": "member", "amount": 50.0, "session_id": "s3"},
                    {"role": "manager", "amount": 50.0, "session_id": "s3"},
                    {"role": "service", "amount": 50.0, "session_id": "s3"},
                ],
            ),
            create_app=_make_vault_concurrent_app,
        ),
    ]
