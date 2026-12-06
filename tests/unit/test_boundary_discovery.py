"""Stage 1 unit & property-based tests for the numerical BoundaryDiscoveryEngine."""

import asyncio
import math
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from core.domain.scare import ExecutableRuleSpec
from core.hypotheses.executable import predict_rule_output
from core.learning.boundary_discovery import BoundaryDiscoveryEngine, z3_interior_probe


async def test_inclusive_vs_exclusive_threshold_distinction() -> None:
    engine = BoundaryDiscoveryEngine()

    async def probe_inclusive(x: float) -> tuple[dict[str, Any], int]:
        eligible = x >= 65.0
        d = round(x * 0.16, 2) if eligible else 0.0
        return {"discount": d, "total": round(x - d, 2), "eligible": eligible}, 200

    iv_inc, unks_inc, samples_inc = await engine.discover_from_observations(
        field_name="subtotal",
        target_endpoint="POST /api/quote",
        initial_observations=[
            (40.0, await probe_inclusive(40.0))[0:2]
            if False
            else (40.0, {"discount": 0.0, "eligible": False}, 200),
            (75.0, {"discount": 12.0, "eligible": True}, 200),
        ],
        probe_fn=probe_inclusive,
        total_budget=16,
    )
    assert len(iv_inc) == 1
    assert iv_inc[0].resolved_exact is True
    assert iv_inc[0].operator == ">="
    assert iv_inc[0].resolved_value == 65.0
    assert iv_inc[0].inferred_rate == 0.16
    assert unks_inc == []
    spec_inc = engine.build_rule_spec_from_intervals(intervals=iv_inc, samples=samples_inc)
    assert spec_inc is not None
    assert spec_inc.params["min_spend"] == 65.0
    assert spec_inc.params["inclusive"] is True

    # Exclusive boundary: strictly x > 50.0
    async def probe_exclusive(x: float) -> tuple[dict[str, Any], int]:
        eligible = x > 50.0
        d = round(x * 0.12, 2) if eligible else 0.0
        return {"discount": d, "total": round(x - d, 2), "eligible": eligible}, 200

    iv_exc, unks_exc, _ = await engine.discover_from_observations(
        field_name="subtotal",
        target_endpoint="POST /api/quote",
        initial_observations=[
            (20.0, {"discount": 0.0, "eligible": False}, 200),
            (90.0, {"discount": 10.8, "eligible": True}, 200),
        ],
        probe_fn=probe_exclusive,
        total_budget=20,
    )
    assert len(iv_exc) == 1
    assert iv_exc[0].resolved_exact is True
    assert iv_exc[0].operator == ">"
    assert iv_exc[0].resolved_value == 50.0
    assert unks_exc == []


async def test_piecewise_min_max_caps_and_floor_rounding() -> None:
    engine = BoundaryDiscoveryEngine()

    # Multi-tier with floor_2dp rounding
    async def probe_tiered(x: float) -> tuple[dict[str, Any], int]:
        rate = 0.15 if x >= 115.0 else (0.05 if x >= 45.0 else 0.0)
        disc = math.floor(x * rate * 100.0) / 100.0
        return {"discount": disc, "total": round(x - disc, 2), "eligible": rate > 0}, 200

    ivs, unks, samples = await engine.discover_from_observations(
        field_name="subtotal",
        target_endpoint="POST /api/tier",
        initial_observations=[
            (10.0, {"discount": 0.0, "eligible": False}, 200),
            (60.0, {"discount": 3.0, "eligible": True}, 200),
            (150.0, {"discount": 22.5, "eligible": True}, 200),
        ],
        probe_fn=probe_tiered,
        total_budget=30,
    )
    assert len(ivs) == 2
    assert ivs[0].resolved_value == 45.0
    assert ivs[1].resolved_value == 115.0
    assert unks == []
    spec = engine.build_rule_spec_from_intervals(intervals=ivs, samples=samples)
    assert spec is not None and spec.rule_kind == "tiered_discount"
    assert spec.params["tiers"][0]["min_spend"] == 45.0
    assert spec.params["tiers"][1]["min_spend"] == 115.0

    # Integer range with BOTH minimum (>= 3) and maximum cap (<= 11)
    async def probe_cap(q: float) -> tuple[dict[str, Any], int]:
        qi = int(q)
        ok = 3 <= qi <= 11
        return {"accepted": ok, "status_code": 200 if ok else 409}, 200 if ok else 409

    cap_ivs, cap_unks, cap_samples = await engine.discover_from_observations(
        field_name="qty",
        target_endpoint="POST /api/cap",
        initial_observations=[
            (1.0, {"accepted": False, "status_code": 409}, 409),
            (6.0, {"accepted": True, "status_code": 200}, 200),
            (20.0, {"accepted": False, "status_code": 409}, 409),
        ],
        probe_fn=probe_cap,
        is_integer=True,
        total_budget=16,
    )
    assert len(cap_ivs) == 2
    kinds = {iv.boundary_kind: iv.resolved_value for iv in cap_ivs}
    assert kinds["minimum"] == 3.0
    assert kinds["cap"] == 11.0
    assert cap_unks == []
    cap_spec = engine.build_rule_spec_from_intervals(
        intervals=cap_ivs, samples=cap_samples, is_integer=True
    )
    assert cap_spec is not None and cap_spec.rule_kind == "inventory_cap"
    assert cap_spec.params["min_stock"] == 3
    assert cap_spec.params["max_stock"] == 11
    assert predict_rule_output(cap_spec, {"qty": 2})["accepted"] is False
    assert predict_rule_output(cap_spec, {"qty": 3})["accepted"] is True
    assert predict_rule_output(cap_spec, {"qty": 11})["accepted"] is True
    assert predict_rule_output(cap_spec, {"qty": 12})["accepted"] is False


async def test_unresolved_interval_recorded_honestly_under_tight_budget() -> None:
    engine = BoundaryDiscoveryEngine()

    async def probe(x: float) -> tuple[dict[str, Any], int]:
        ok = x >= 137.42
        return {"discount": round(x * 0.1, 2) if ok else 0.0, "eligible": ok}, 200

    ivs, unks, _ = await engine.discover_from_observations(
        field_name="subtotal",
        target_endpoint="POST /api/tight",
        initial_observations=[
            (10.0, {"discount": 0.0, "eligible": False}, 200),
            (200.0, {"discount": 20.0, "eligible": True}, 200),
        ],
        probe_fn=probe,
        total_budget=3,
    )
    assert len(ivs) == 1
    assert ivs[0].resolved_exact is False
    assert ivs[0].operator == "unresolved"
    assert ivs[0].lower_bound < 137.42 <= ivs[0].upper_bound
    assert len(unks) == 1 and unks[0].reason == "budget_exhausted"


@given(cutoff=st.integers(min_value=12, max_value=180))
@settings(max_examples=12)
def test_property_binary_search_converges_for_arbitrary_cutoffs(cutoff: int) -> None:
    async def _run() -> None:
        engine = BoundaryDiscoveryEngine()
        spec = ExecutableRuleSpec(
            rule_kind="threshold_discount", params={"min_spend": float(cutoff), "rate": 0.15}
        )

        async def _probe(x: float) -> tuple[dict[str, Any], int]:
            return predict_rule_output(spec, {"subtotal": x}), 200

        ivs, _, _ = await engine.discover_from_observations(
            field_name="subtotal",
            target_endpoint="POST /api/prop",
            initial_observations=[
                (5.0, await _probe(5.0))[0:2]
                if False
                else (5.0, {"discount": 0.0, "eligible": False}, 200),
                (220.0, predict_rule_output(spec, {"subtotal": 220.0}), 200),
            ],
            probe_fn=_probe,
            total_budget=20,
        )
        assert len(ivs) == 1
        assert ivs[0].lower_bound < float(cutoff) <= ivs[0].upper_bound
        assert (ivs[0].upper_bound - ivs[0].lower_bound) <= 0.1

    asyncio.run(_run())


def test_z3_interior_probe_stays_inside_bracket() -> None:
    pt = z3_interior_probe(10.0, 20.0, tested={15.0}, is_integer=False)
    assert 10.0 < pt < 20.0
    assert pt != 15.0
