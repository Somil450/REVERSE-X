"""ReverseBench catalog of 10 controlled benchmark applications (dev/val/eval splits)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from core.domain.scare import CandidateExperiment, ExecutableRuleSpec, Hypothesis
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
    ground_truth_rule: ExecutableRuleSpec
    held_out_traces: list[DifferentialTrace]
    candidate_probes: list[CandidateExperiment]
    create_app: Callable[[], FastAPI]
    initial_hypotheses_factory: Callable[[], list[Hypothesis]]


class _ProbePayload(BaseModel):
    subtotal: float = 0.0
    amount: float = 0.0
    qty: int = 1
    current_state: str = ""
    score: float = 0.0


def _make_pricing_app(
    *,
    title: str,
    endpoint: str,
    rule_spec: ExecutableRuleSpec,
) -> FastAPI:
    from core.hypotheses.executable import predict_rule_output

    app = FastAPI(title=title)
    state = {"calls": 0}

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/__bench/reset")
    def bench_reset() -> dict[str, str]:
        state["calls"] = 0
        return {"reset": "ok"}

    @app.post(endpoint)
    def evaluate(payload: _ProbePayload) -> dict[str, Any]:
        state["calls"] += 1
        inp = payload.model_dump()
        out = predict_rule_output(rule_spec, inp)
        if out.get("status_code") == 409:
            raise HTTPException(status_code=409, detail="Constraint rejected by hidden rule")
        return out

    return app


def _pricing_hypotheses(endpoint: str) -> list[Hypothesis]:
    hyps = [
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name="Flat 10% discount",
            description="10% regardless of subtotal",
            rule_spec=ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.10}),
        ),
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name="Flat 20% discount",
            description="20% regardless of subtotal",
            rule_spec=ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.20}),
        ),
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name="Threshold >= 50 -> 10% off",
            description="10% when subtotal >= 50",
            rule_spec=ExecutableRuleSpec(
                rule_kind="threshold_discount", params={"min_spend": 50.0, "rate": 0.10}
            ),
        ),
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name="Threshold >= 100 -> $15 off",
            description="$15 off when subtotal >= 100",
            rule_spec=ExecutableRuleSpec(
                rule_kind="threshold_discount",
                params={"min_spend": 100.0, "discount_amount": 15.0},
            ),
        ),
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name="Tiered (50->5%, 100->15%)",
            description="Tiered discount",
            rule_spec=ExecutableRuleSpec(
                rule_kind="tiered_discount",
                params={
                    "tiers": [
                        {"min_spend": 50.0, "rate": 0.05},
                        {"min_spend": 100.0, "rate": 0.15},
                    ]
                },
            ),
        ),
    ]
    for h in hyps:
        h.weight = 1.0 / len(hyps)
    return hyps


def _cap_hypotheses(endpoint: str) -> list[Hypothesis]:
    hyps = [
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name=f"Cap <= {cap}",
            description=f"Accepts qty in [1, {cap}]",
            rule_spec=ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": cap}),
        )
        for cap in (3, 5, 7, 10, 20)
    ]
    for h in hyps:
        h.weight = 1.0 / len(hyps)
    return hyps


def _state_hypotheses(endpoint: str) -> list[Hypothesis]:
    hyps = [
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name="Allow from TODO or REVIEW",
            description="Transition permitted from TODO or REVIEW",
            rule_spec=ExecutableRuleSpec(
                rule_kind="state_guard",
                params={"allowed_from": ["TODO", "REVIEW"], "next_state": "DONE"},
            ),
        ),
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name="Allow only from IN_PROGRESS",
            description="Transition permitted strictly from IN_PROGRESS",
            rule_spec=ExecutableRuleSpec(
                rule_kind="state_guard",
                params={"allowed_from": ["IN_PROGRESS"], "next_state": "DONE"},
            ),
        ),
        Hypothesis(
            rule_target=f"POST {endpoint}",
            name="Allow from TODO or IN_PROGRESS",
            description="Transition permitted from TODO or IN_PROGRESS",
            rule_spec=ExecutableRuleSpec(
                rule_kind="state_guard",
                params={"allowed_from": ["TODO", "IN_PROGRESS"], "next_state": "DONE"},
            ),
        ),
    ]
    for h in hyps:
        h.weight = 1.0 / len(hyps)
    return hyps


def _pricing_probes(endpoint: str) -> list[CandidateExperiment]:
    return [
        CandidateExperiment(
            target_endpoint_or_control=f"POST {endpoint}",
            method="POST",
            inputs={"subtotal": v},
            semantic_relevance=0.9 if v in (60, 120) else 0.3,
        )
        for v in (10, 20, 30, 40, 60, 80, 120, 150)
    ]


def _cap_probes(endpoint: str) -> list[CandidateExperiment]:
    return [
        CandidateExperiment(
            target_endpoint_or_control=f"POST {endpoint}",
            method="POST",
            inputs={"qty": q},
            semantic_relevance=0.8 if q in (4, 6, 8) else 0.3,
        )
        for q in (1, 2, 4, 6, 8, 12, 18, 25)
    ]


def _state_probes(endpoint: str) -> list[CandidateExperiment]:
    return [
        CandidateExperiment(
            target_endpoint_or_control=f"POST {endpoint}",
            method="POST",
            inputs={"current_state": s},
            semantic_relevance=0.85,
        )
        for s in ("TODO", "IN_PROGRESS", "REVIEW", "DONE")
    ]


def _pricing_traces(endpoint: str) -> list[DifferentialTrace]:
    return [
        DifferentialTrace(
            name="pricing_eval",
            steps=[
                TraceStep(method="POST", path=endpoint, payload={"subtotal": v})
                for v in (0, 25, 50, 75, 100, 140)
            ],
        )
    ]


def _cap_traces(endpoint: str) -> list[DifferentialTrace]:
    return [
        DifferentialTrace(
            name="capacity_eval",
            steps=[
                TraceStep(method="POST", path=endpoint, payload={"qty": q})
                for q in (1, 3, 5, 7, 10, 15, 22)
            ],
        )
    ]


def _state_traces(endpoint: str) -> list[DifferentialTrace]:
    return [
        DifferentialTrace(
            name="state_eval",
            steps=[
                TraceStep(method="POST", path=endpoint, payload={"current_state": st})
                for st in ("TODO", "IN_PROGRESS", "REVIEW", "DONE")
            ],
        )
    ]


def get_benchmark_catalog() -> list[BenchmarkAppSpec]:
    """Return the 10 ReverseBench applications separated into dev, val, and eval splits."""
    specs_raw: list[tuple[str, str, SplitKind, str, str, str, ExecutableRuleSpec, str]] = [
        (
            "cart_core",
            "CartCore",
            "dev",
            "shopping cart threshold discount",
            "low",
            "/api/cart/total",
            ExecutableRuleSpec(
                rule_kind="threshold_discount", params={"min_spend": 50.0, "rate": 0.10}
            ),
            "pricing",
        ),
        (
            "discount_lab",
            "DiscountLab",
            "dev",
            "multi-tier discount pricing",
            "medium",
            "/api/discount/calc",
            ExecutableRuleSpec(
                rule_kind="tiered_discount",
                params={
                    "tiers": [
                        {"min_spend": 50.0, "rate": 0.05},
                        {"min_spend": 100.0, "rate": 0.15},
                    ]
                },
            ),
            "pricing",
        ),
        (
            "stock_vault",
            "StockVault",
            "dev",
            "inventory stock reservation limit",
            "low",
            "/api/inventory/reserve",
            ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 5}),
            "cap",
        ),
        (
            "task_flow",
            "TaskFlow",
            "dev",
            "task status state machine transition",
            "medium",
            "/api/tasks/complete",
            ExecutableRuleSpec(
                rule_kind="state_guard",
                params={"allowed_from": ["IN_PROGRESS"], "next_state": "DONE"},
            ),
            "state",
        ),
        (
            "park_meter",
            "ParkMeter",
            "val",
            "parking lot spot capacity",
            "low",
            "/api/parking/enter",
            ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 10}),
            "cap",
        ),
        (
            "book_shelf",
            "BookShelf",
            "val",
            "library book loan cap",
            "low",
            "/api/library/borrow",
            ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 3}),
            "cap",
        ),
        (
            "quiz_engine",
            "QuizEngine",
            "val",
            "quiz threshold reward discount",
            "medium",
            "/api/quiz/reward",
            ExecutableRuleSpec(
                rule_kind="threshold_discount",
                params={"min_spend": 100.0, "discount_amount": 15.0},
            ),
            "pricing",
        ),
        (
            "room_reserve",
            "RoomReserve",
            "eval",
            "booking max stay nights cap",
            "medium",
            "/api/rooms/book",
            ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 7}),
            "cap",
        ),
        (
            "sub_cycle",
            "SubCycle",
            "eval",
            "subscription billing discount",
            "medium",
            "/api/subscription/quote",
            ExecutableRuleSpec(
                rule_kind="threshold_discount", params={"min_spend": 50.0, "rate": 0.10}
            ),
            "pricing",
        ),
        (
            "ledger_sim",
            "LedgerSim",
            "eval",
            "synthetic banking transfer limit",
            "high",
            "/api/ledger/transfer",
            ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 10}),
            "cap",
        ),
    ]

    catalog: list[BenchmarkAppSpec] = []
    for app_id, name, split, hint, comp, ep, rule, family in specs_raw:
        if family == "pricing":

            def _make_hyps_p(e: str = ep) -> list[Hypothesis]:
                return _pricing_hypotheses(e)

            hyps_fn: Callable[[], list[Hypothesis]] = _make_hyps_p
            probes = _pricing_probes(ep)
            traces = _pricing_traces(ep)
        elif family == "cap":

            def _make_hyps_c(e: str = ep) -> list[Hypothesis]:
                return _cap_hypotheses(e)

            hyps_fn = _make_hyps_c
            probes = _cap_probes(ep)
            traces = _cap_traces(ep)
        else:

            def _make_hyps_s(e: str = ep) -> list[Hypothesis]:
                return _state_hypotheses(e)

            hyps_fn = _make_hyps_s
            probes = _state_probes(ep)
            traces = _state_traces(ep)

        def _make_app(n: str = name, e: str = ep, r: ExecutableRuleSpec = rule) -> FastAPI:
            return _make_pricing_app(title=n, endpoint=e, rule_spec=r)

        catalog.append(
            BenchmarkAppSpec(
                app_id=app_id,
                name=name,
                split=split,
                domain_hint=hint,
                complexity=comp,
                endpoint_path=ep,
                ground_truth_rule=rule,
                held_out_traces=traces,
                candidate_probes=probes,
                create_app=_make_app,
                initial_hypotheses_factory=hyps_fn,
            )
        )
    return catalog
