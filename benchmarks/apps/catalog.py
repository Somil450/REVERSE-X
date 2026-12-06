"""ReverseBench 20-app controlled benchmark catalog (8 dev, 6 val, plus 6 isolated eval apps)."""

import asyncio
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException

from benchmarks.apps.eval_catalog import (
    BenchmarkAppSpec,
    EvalPayload,
    SplitKind,
    _cap_eval_traces,
    _make_stateless_rule_app,
    _neutral_probes,
    _pricing_eval_traces,
    get_eval_catalog,
)
from core.domain.scare import ExecutableRuleSpec
from core.domain.verification import DifferentialTrace, TraceStep

__all__ = ["BenchmarkAppSpec", "SplitKind", "get_benchmark_catalog", "get_dev_val_catalog"]


def _make_sqlite_ledger_app() -> FastAPI:
    """Dev persistent SQLite account ledger app with per-transaction overdraft cap."""
    app = FastAPI(title="SQLiteLedger")
    db_file = Path(tempfile.mkdtemp(prefix="rx_dev_ledger_")) / "ledger.db"

    def _init_db() -> None:
        with sqlite3.connect(db_file) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS accounts (id INTEGER PRIMARY KEY, balance REAL)"
            )
            conn.execute("DELETE FROM accounts")
            conn.execute("INSERT INTO accounts(id, balance) VALUES (1, 1000.0)")
            conn.commit()

    _init_db()

    @app.post("/__bench/reset")
    def reset() -> dict[str, str]:
        _init_db()
        return {"reset": "ok"}

    @app.post("/api/ledger/debit")
    def debit(payload: EvalPayload) -> dict[str, Any]:
        if payload.amount <= 0 or payload.amount > 45.0:
            raise HTTPException(status_code=409, detail="Single debit cap exceeded")
        with sqlite3.connect(db_file) as conn:
            bal = float(conn.execute("SELECT balance FROM accounts WHERE id = 1").fetchone()[0])
            if bal < payload.amount:
                raise HTTPException(status_code=409, detail="Insufficient balance")
            conn.execute("UPDATE accounts SET balance = ? WHERE id = 1", (bal - payload.amount,))
            conn.commit()
        return {"accepted": True, "status_code": 200}

    @app.get("/api/ledger/balance")
    def balance() -> dict[str, float]:
        with sqlite3.connect(db_file) as conn:
            bal = float(conn.execute("SELECT balance FROM accounts WHERE id = 1").fetchone()[0])
        return {"balance": round(bal, 2)}

    return app


def _make_order_pipeline_app() -> FastAPI:
    """Dev multi-endpoint relational workflow: orders -> items -> checkout."""
    app = FastAPI(title="OrderPipeline")
    orders: dict[int, dict[str, Any]] = {1: {"status": "OPEN", "items": []}}

    @app.post("/__bench/reset")
    def reset() -> dict[str, str]:
        orders.clear()
        orders[1] = {"status": "OPEN", "items": []}
        return {"reset": "ok"}

    @app.post("/api/orders")
    def create_order(payload: dict[str, Any]) -> dict[str, Any]:
        oid = int(payload.get("order_id", len(orders) + 1))
        orders[oid] = {"status": "OPEN", "items": []}
        return {"order_id": oid, "status": "OPEN"}

    @app.post("/api/orders/items")
    def add_item(payload: dict[str, Any]) -> dict[str, Any]:
        oid = int(payload.get("order_id", 1))
        if oid not in orders:
            raise HTTPException(status_code=404, detail="Unknown order")
        orders[oid]["items"].append(float(payload.get("amount", 10.0)))
        return {"order_id": oid, "item_count": len(orders[oid]["items"])}

    @app.post("/api/orders/checkout")
    def checkout(payload: EvalPayload) -> dict[str, Any]:
        # Rule: subtotal >= 25.0 and qty <= 4
        if payload.subtotal < 25.0 or payload.qty < 1 or payload.qty > 4:
            raise HTTPException(status_code=409, detail="Checkout constraint rejected")
        return {"accepted": True, "status_code": 200}

    return app


def _make_event_queue_app() -> FastAPI:
    """Val async event queue app with background asyncio worker."""
    app = FastAPI(title="EventQueue")
    jobs: dict[str, str] = {}
    q: asyncio.Queue[str] = asyncio.Queue()

    async def _consume() -> None:
        while not q.empty():
            jid = await q.get()
            await asyncio.sleep(0.005)
            jobs[jid] = "COMPLETED"
            q.task_done()

    @app.post("/__bench/reset")
    def reset() -> dict[str, str]:
        jobs.clear()
        return {"reset": "ok"}

    @app.post("/api/events/submit")
    async def submit(payload: EvalPayload) -> dict[str, Any]:
        if payload.qty < 1 or payload.qty > 3 or payload.role not in {"worker", "admin"}:
            raise HTTPException(status_code=409, detail="Invalid event priority or role")
        jid = f"ev_{len(jobs) + 1}"
        jobs[jid] = "QUEUED"
        await q.put(jid)
        asyncio.create_task(_consume())
        return {"accepted": True, "status_code": 200, "job_id": jid}

    @app.get("/api/events/{job_id}")
    async def get_status(job_id: str) -> dict[str, str]:
        await asyncio.sleep(0.015)
        if job_id not in jobs:
            raise HTTPException(status_code=404, detail="Job missing")
        return {"job_id": job_id, "state": jobs[job_id]}

    return app


def _make_session_lock_app() -> FastAPI:
    """Val concurrent optimistic-lock session reservation app."""
    app = FastAPI(title="SessionLock")
    sessions: dict[str, int] = {}

    @app.post("/__bench/reset")
    def reset() -> dict[str, str]:
        sessions.clear()
        return {"reset": "ok"}

    @app.post("/api/sessions/commit")
    def commit(payload: EvalPayload) -> dict[str, Any]:
        if payload.qty < 1 or payload.qty > 2 or payload.role not in {"editor", "admin"}:
            raise HTTPException(status_code=409, detail="Session commit conflict or denied")
        sessions[payload.session_id] = sessions.get(payload.session_id, 0) + 1
        return {"accepted": True, "status_code": 200, "rev": sessions[payload.session_id]}

    return app


def _state_eval_traces(ep: str) -> list[DifferentialTrace]:
    return [
        DifferentialTrace(
            name="state_eval",
            steps=[
                TraceStep(method="POST", path=ep, payload={"current_state": st})
                for st in ("TODO", "IN_PROGRESS", "REVIEW", "DONE")
            ],
        )
    ]


def _check_sqlite_ledger(client: Any) -> bool:
    r0 = client.get("/api/ledger/balance")
    r1 = client.post("/api/ledger/debit", json={"amount": 25.0})
    r2 = client.get("/api/ledger/balance")
    return bool(
        r0.status_code == 200
        and r1.status_code == 200
        and r2.json().get("balance", 0.0) < r0.json().get("balance", 0.0)
    )


def _check_order_pipeline(client: Any) -> bool:
    r0 = client.post("/api/orders", json={"order_id": 7})
    r1 = client.post("/api/orders/items", json={"order_id": 7, "amount": 35.0})
    r2 = client.post("/api/orders/checkout", json={"subtotal": 35.0, "qty": 2})
    return bool(r0.status_code == 200 and r1.status_code == 200 and r2.status_code == 200)


def _check_event_queue_async(client: Any) -> bool:
    r1 = client.post("/api/events/submit", json={"role": "worker", "qty": 2})
    if r1.status_code != 200:
        return False
    jid = r1.json().get("job_id")
    r2 = client.get(f"/api/events/{jid}")
    return r2.status_code == 200 and r2.json().get("state") in {"QUEUED", "COMPLETED"}


def get_dev_val_catalog() -> list[BenchmarkAppSpec]:
    """Return the 14 dev/val applications (8 dev + 6 val)."""
    cart_rule = ExecutableRuleSpec(
        rule_kind="threshold_discount", params={"min_spend": 50.0, "rate": 0.10}
    )
    disc_rule = ExecutableRuleSpec(
        rule_kind="tiered_discount",
        params={"tiers": [{"min_spend": 50.0, "rate": 0.05}, {"min_spend": 100.0, "rate": 0.15}]},
    )
    stock_rule = ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 5})
    task_rule = ExecutableRuleSpec(
        rule_kind="state_guard", params={"allowed_from": ["IN_PROGRESS"], "next_state": "DONE"}
    )
    ship_rule = ExecutableRuleSpec(rule_kind="flat_fee", params={"fee": 7.5})
    promo_rule = ExecutableRuleSpec(
        rule_kind="constraint_guard",
        expression="role in ['vip', 'staff'] and subtotal >= 40",
    )
    sqlite_rule = ExecutableRuleSpec(rule_kind="constraint_guard", expression="0 < amount <= 45")
    order_rule = ExecutableRuleSpec(
        rule_kind="constraint_guard", expression="subtotal >= 25 and 1 <= qty <= 4"
    )

    park_rule = ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 10})
    book_rule = ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 3})
    quiz_rule = ExecutableRuleSpec(
        rule_kind="threshold_discount", params={"min_spend": 100.0, "discount_amount": 15.0}
    )
    event_rule = ExecutableRuleSpec(
        rule_kind="constraint_guard",
        expression="role in ['worker', 'admin'] and 1 <= qty <= 3",
    )
    rbac_rule = ExecutableRuleSpec(
        rule_kind="constraint_guard",
        expression="(role in ['admin', 'manager'] and amount > 0) "
        "or (role == 'member' and 0 < amount <= 100)",
    )
    session_rule = ExecutableRuleSpec(
        rule_kind="constraint_guard",
        expression="role in ['editor', 'admin'] and 1 <= qty <= 2",
    )

    pricing_probes = [{"subtotal": v} for v in (10, 20, 40, 60, 80, 100, 120, 150)]
    cap_probes = [{"qty": q} for q in (1, 2, 3, 4, 6, 8, 12, 18)]

    return [
        # --- 8 DEV APPS ---
        BenchmarkAppSpec(
            app_id="cart_core",
            name="CartCore",
            split="dev",
            domain_hint="shopping cart threshold discount",
            complexity="low",
            endpoint_path="/api/cart/total",
            schema_family="pricing",
            features=["complex_constraints"],
            seed_inputs=[{"subtotal": 20.0}, {"subtotal": 100.0}],
            ground_truth_rule=cart_rule,
            held_out_traces=_pricing_eval_traces("/api/cart/total"),
            candidate_probes=_neutral_probes("/api/cart/total", pricing_probes),
            create_app=lambda: _make_stateless_rule_app("CartCore", "/api/cart/total", cart_rule),
        ),
        BenchmarkAppSpec(
            app_id="discount_lab",
            name="DiscountLab",
            split="dev",
            domain_hint="multi-tier discount pricing",
            complexity="medium",
            endpoint_path="/api/discount/calc",
            schema_family="pricing",
            features=["complex_constraints"],
            seed_inputs=[{"subtotal": 20.0}, {"subtotal": 100.0}],
            ground_truth_rule=disc_rule,
            held_out_traces=_pricing_eval_traces("/api/discount/calc"),
            candidate_probes=_neutral_probes("/api/discount/calc", pricing_probes),
            create_app=lambda: _make_stateless_rule_app(
                "DiscountLab", "/api/discount/calc", disc_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="stock_vault",
            name="StockVault",
            split="dev",
            domain_hint="inventory stock reservation limit",
            complexity="low",
            endpoint_path="/api/inventory/reserve",
            schema_family="capacity",
            features=["complex_constraints"],
            seed_inputs=[{"qty": 1}, {"qty": 25}],
            ground_truth_rule=stock_rule,
            held_out_traces=_cap_eval_traces("/api/inventory/reserve"),
            candidate_probes=_neutral_probes("/api/inventory/reserve", cap_probes),
            create_app=lambda: _make_stateless_rule_app(
                "StockVault", "/api/inventory/reserve", stock_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="task_flow",
            name="TaskFlow",
            split="dev",
            domain_hint="task workflow state machine transition",
            complexity="medium",
            endpoint_path="/api/tasks/complete",
            schema_family="state",
            features=["complex_constraints"],
            seed_inputs=[{"current_state": "DONE"}, {"current_state": "IN_PROGRESS"}],
            ground_truth_rule=task_rule,
            held_out_traces=_state_eval_traces("/api/tasks/complete"),
            candidate_probes=_neutral_probes(
                "/api/tasks/complete",
                [{"current_state": s} for s in ("TODO", "IN_PROGRESS", "REVIEW", "DONE")],
            ),
            create_app=lambda: _make_stateless_rule_app(
                "TaskFlow", "/api/tasks/complete", task_rule
            ),
            domain_states=["TODO", "IN_PROGRESS", "REVIEW", "DONE"],
        ),
        BenchmarkAppSpec(
            app_id="shipping_calc",
            name="ShippingCalc",
            split="dev",
            domain_hint="flat shipping surcharge computation",
            complexity="low",
            endpoint_path="/api/shipping/quote",
            schema_family="pricing",
            features=["complex_constraints"],
            seed_inputs=[{"subtotal": 15.0}, {"subtotal": 85.0}],
            ground_truth_rule=ship_rule,
            held_out_traces=_pricing_eval_traces("/api/shipping/quote"),
            candidate_probes=_neutral_probes("/api/shipping/quote", pricing_probes),
            create_app=lambda: _make_stateless_rule_app(
                "ShippingCalc", "/api/shipping/quote", ship_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="promo_stack",
            name="PromoStack",
            split="dev",
            domain_hint="role-dependent vip coupon threshold constraint",
            complexity="medium",
            endpoint_path="/api/promo/apply",
            schema_family="constraint",
            features=["role_dependent", "complex_constraints"],
            seed_inputs=[
                {"role": "vip", "subtotal": 60.0},
                {"role": "guest", "subtotal": 60.0},
            ],
            ground_truth_rule=promo_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="promo_eval",
                    steps=[
                        TraceStep(
                            method="POST",
                            path="/api/promo/apply",
                            payload={"role": r, "subtotal": s},
                        )
                        for r, s in (
                            ("vip", 40.0),
                            ("staff", 60.0),
                            ("vip", 20.0),
                            ("member", 100.0),
                            ("guest", 50.0),
                        )
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/promo/apply",
                [
                    {"role": "staff", "subtotal": 50.0},
                    {"role": "vip", "subtotal": 20.0},
                    {"role": "member", "subtotal": 60.0},
                    {"role": "admin", "subtotal": 60.0},
                    {"role": "staff", "subtotal": 30.0},
                    {"role": "vip", "subtotal": 40.0},
                ],
            ),
            create_app=lambda: _make_stateless_rule_app(
                "PromoStack", "/api/promo/apply", promo_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="sqlite_ledger",
            name="SQLiteLedger",
            split="dev",
            domain_hint="persistent sqlite ledger overdraft and transaction cap",
            complexity="high",
            endpoint_path="/api/ledger/debit",
            schema_family="constraint",
            features=["persistent_state", "complex_constraints"],
            seed_inputs=[{"amount": 10.0}, {"amount": 80.0}],
            ground_truth_rule=sqlite_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="ledger_eval",
                    steps=[
                        TraceStep(method="POST", path="/api/ledger/debit", payload={"amount": a})
                        for a in (0.0, 15.0, 45.0, 46.0, 75.0)
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/ledger/debit",
                [{"amount": a} for a in (20.0, 35.0, 45.0, 46.0, 50.0, 60.0)],
            ),
            create_app=_make_sqlite_ledger_app,
            stateful_check=_check_sqlite_ledger,
        ),
        BenchmarkAppSpec(
            app_id="order_pipeline",
            name="OrderPipeline",
            split="dev",
            domain_hint="multi-endpoint relational order items checkout pipeline",
            complexity="high",
            endpoint_path="/api/orders/checkout",
            schema_family="constraint",
            features=["multi_endpoint", "relational_data", "complex_constraints"],
            seed_inputs=[{"subtotal": 40.0, "qty": 2}, {"subtotal": 10.0, "qty": 2}],
            ground_truth_rule=order_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="order_eval",
                    steps=[
                        TraceStep(
                            method="POST",
                            path="/api/orders/checkout",
                            payload={"subtotal": s, "qty": q},
                        )
                        for s, q in (
                            (25.0, 1),
                            (50.0, 4),
                            (50.0, 5),
                            (20.0, 2),
                            (80.0, 3),
                        )
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/orders/checkout",
                [
                    {"subtotal": 25.0, "qty": 2},
                    {"subtotal": 30.0, "qty": 4},
                    {"subtotal": 30.0, "qty": 5},
                    {"subtotal": 20.0, "qty": 4},
                    {"subtotal": 100.0, "qty": 6},
                ],
            ),
            create_app=_make_order_pipeline_app,
            stateful_check=_check_order_pipeline,
        ),
        # --- 6 VAL APPS ---
        BenchmarkAppSpec(
            app_id="park_meter",
            name="ParkMeter",
            split="val",
            domain_hint="parking lot capacity cap",
            complexity="low",
            endpoint_path="/api/parking/enter",
            schema_family="capacity",
            features=["complex_constraints"],
            seed_inputs=[{"qty": 1}, {"qty": 25}],
            ground_truth_rule=park_rule,
            held_out_traces=_cap_eval_traces("/api/parking/enter"),
            candidate_probes=_neutral_probes("/api/parking/enter", cap_probes),
            create_app=lambda: _make_stateless_rule_app(
                "ParkMeter", "/api/parking/enter", park_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="book_shelf",
            name="BookShelf",
            split="val",
            domain_hint="library book loan cap",
            complexity="low",
            endpoint_path="/api/library/borrow",
            schema_family="capacity",
            features=["complex_constraints"],
            seed_inputs=[{"qty": 1}, {"qty": 25}],
            ground_truth_rule=book_rule,
            held_out_traces=_cap_eval_traces("/api/library/borrow"),
            candidate_probes=_neutral_probes("/api/library/borrow", cap_probes),
            create_app=lambda: _make_stateless_rule_app(
                "BookShelf", "/api/library/borrow", book_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="quiz_engine",
            name="QuizEngine",
            split="val",
            domain_hint="quiz threshold fixed reward discount",
            complexity="medium",
            endpoint_path="/api/quiz/reward",
            schema_family="pricing",
            features=["complex_constraints"],
            seed_inputs=[{"subtotal": 20.0}, {"subtotal": 120.0}],
            ground_truth_rule=quiz_rule,
            held_out_traces=_pricing_eval_traces("/api/quiz/reward"),
            candidate_probes=_neutral_probes("/api/quiz/reward", pricing_probes),
            create_app=lambda: _make_stateless_rule_app(
                "QuizEngine", "/api/quiz/reward", quiz_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="event_queue",
            name="EventQueue",
            split="val",
            domain_hint="asynchronous background worker event queue",
            complexity="high",
            endpoint_path="/api/events/submit",
            schema_family="constraint",
            features=["async_events", "role_dependent", "multi_endpoint"],
            seed_inputs=[{"role": "worker", "qty": 1}, {"role": "guest", "qty": 1}],
            ground_truth_rule=event_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="event_eval",
                    steps=[
                        TraceStep(
                            method="POST",
                            path="/api/events/submit",
                            payload={"role": r, "qty": q},
                        )
                        for r, q in (
                            ("worker", 2),
                            ("admin", 3),
                            ("worker", 4),
                            ("member", 1),
                            ("guest", 2),
                        )
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/events/submit",
                [
                    {"role": "admin", "qty": 2},
                    {"role": "worker", "qty": 3},
                    {"role": "worker", "qty": 4},
                    {"role": "member", "qty": 2},
                    {"role": "editor", "qty": 2},
                ],
            ),
            create_app=_make_event_queue_app,
            stateful_check=_check_event_queue_async,
        ),
        BenchmarkAppSpec(
            app_id="tenant_rbac",
            name="TenantRBAC",
            split="val",
            domain_hint="role-dependent tenant spending approval policy",
            complexity="high",
            endpoint_path="/api/rbac/approve",
            schema_family="constraint",
            features=["role_dependent", "complex_constraints"],
            seed_inputs=[
                {"role": "admin", "amount": 150.0},
                {"role": "guest", "amount": 50.0},
            ],
            ground_truth_rule=rbac_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="rbac_eval",
                    steps=[
                        TraceStep(
                            method="POST",
                            path="/api/rbac/approve",
                            payload={"role": r, "amount": a},
                        )
                        for r, a in (
                            ("admin", 500.0),
                            ("manager", 150.0),
                            ("member", 80.0),
                            ("member", 150.0),
                            ("guest", 20.0),
                        )
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/rbac/approve",
                [
                    {"role": "manager", "amount": 150.0},
                    {"role": "member", "amount": 80.0},
                    {"role": "member", "amount": 150.0},
                    {"role": "staff", "amount": 80.0},
                    {"role": "treasurer", "amount": 150.0},
                ],
            ),
            create_app=lambda: _make_stateless_rule_app(
                "TenantRBAC", "/api/rbac/approve", rbac_rule
            ),
        ),
        BenchmarkAppSpec(
            app_id="session_lock",
            name="SessionLock",
            split="val",
            domain_hint="concurrent session optimistic commit gate",
            complexity="high",
            endpoint_path="/api/sessions/commit",
            schema_family="constraint",
            features=["concurrent_sessions", "role_dependent"],
            seed_inputs=[
                {"role": "editor", "qty": 1, "session_id": "s1"},
                {"role": "guest", "qty": 1, "session_id": "s2"},
            ],
            ground_truth_rule=session_rule,
            held_out_traces=[
                DifferentialTrace(
                    name="session_eval",
                    steps=[
                        TraceStep(
                            method="POST",
                            path="/api/sessions/commit",
                            payload={"role": r, "qty": q, "session_id": sid},
                        )
                        for r, q, sid in (
                            ("editor", 1, "s1"),
                            ("admin", 2, "s2"),
                            ("editor", 3, "s1"),
                            ("member", 1, "s3"),
                            ("guest", 1, "s1"),
                        )
                    ],
                )
            ],
            candidate_probes=_neutral_probes(
                "/api/sessions/commit",
                [
                    {"role": "admin", "qty": 2, "session_id": "s2"},
                    {"role": "editor", "qty": 2, "session_id": "s1"},
                    {"role": "editor", "qty": 3, "session_id": "s1"},
                    {"role": "member", "qty": 1, "session_id": "s3"},
                    {"role": "worker", "qty": 1, "session_id": "s3"},
                ],
            ),
            create_app=_make_session_lock_app,
        ),
    ]


def get_benchmark_catalog() -> list[BenchmarkAppSpec]:
    """Return the complete 20-app ReverseBench catalog (8 dev, 6 val, 6 isolated eval)."""
    return [*get_dev_val_catalog(), *get_eval_catalog()]
