"""General-purpose numerical boundary discovery engine using binary search and Z3."""

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from z3 import Int, Real, Solver, sat

from core.domain.behavior import IRBoundaryInterval, IRUnknown
from core.domain.scare import ExecutableRuleSpec

NumericProbeFn = Callable[[float], Awaitable[tuple[dict[str, Any], int]]]


@dataclass
class BoundarySample:
    """Single observed sample along a continuous or integer numeric input axis."""

    x: float
    status_code: int
    output: dict[str, Any]
    regime: tuple[Any, ...]


def classify_observation_regime(
    x: float, output: dict[str, Any], status_code: int
) -> tuple[Any, ...]:
    """Map an HTTP/target response onto a structural equivalence regime without hardcoding."""
    effective_status = (
        int(output.get("status_code", status_code)) if isinstance(output, dict) else status_code
    )
    if effective_status >= 400:
        return ("rejected", effective_status)

    if isinstance(output, dict) and "discount" in output:
        disc = float(output.get("discount", 0.0))
        eligible = bool(output.get("eligible", disc > 0.0))
        if not eligible or disc == 0.0:
            return ("no_discount", 0.0)
        if x > 0.0:
            rate = round(disc / x, 4)
            # Detect exact linear rate vs constant fixed rebate once >=2 points exist downstream
            return ("positive_discount", rate, round(disc, 4))
        return ("positive_discount", 0.0, round(disc, 4))

    if isinstance(output, dict) and "fee" in output:
        return ("fee", round(float(output.get("fee", 0.0)), 4))

    return ("accepted", 200)


def _same_pricing_family(
    r1: tuple[Any, ...],
    r2: tuple[Any, ...],
    x1: float,
    x2: float,
) -> bool:
    """Check whether two observations belong to the same continuous rate/fixed regime."""
    if r1[0] != r2[0]:
        return False
    if r1[0] != "positive_discount":
        return r1 == r2
    # Same proportional rate OR exact same fixed dollar rebate
    rate1, amt1 = float(r1[1]), float(r1[2])
    rate2, amt2 = float(r2[1]), float(r2[2])
    if x1 > 0 and x2 > 0 and abs(rate1 - rate2) <= 0.002:
        return True
    return abs(amt1 - amt2) <= 0.01


def z3_interior_probe(
    lo: float,
    hi: float,
    *,
    tested: set[float],
    is_integer: bool = False,
    eps: float = 0.01,
) -> float:
    """Use Z3 SMT to pick a midpoint/interior probe inside (lo, hi) avoiding tested values."""
    if is_integer:
        lo_i = math.floor(lo)
        hi_i = math.ceil(hi)
        if hi_i - lo_i <= 1:
            return float(lo_i)
        s = Solver()
        v = Int("v")
        s.add(v > lo_i, v < hi_i)
        mid_i = (lo_i + hi_i) // 2
        if float(mid_i) not in tested and lo_i < mid_i < hi_i:
            return float(mid_i)
        for t in tested:
            if t.is_integer():
                s.add(v != int(t))
        if s.check() == sat:
            return float(s.model()[v].as_long())
        return float(mid_i)

    # Continuous domain: bisect normally, preferring clean decimal/integer splits when narrow
    mid = round((lo + hi) / 2.0, 4)
    if (hi - lo) <= 1.2:
        clean_cands = [
            float(k)
            for k in range(math.floor(lo) + 1, math.ceil(hi) + 1)
            if lo + eps <= float(k) <= hi - eps and float(k) not in tested
        ]
        if clean_cands:
            return clean_cands[len(clean_cands) // 2]

    if mid not in tested and lo < mid < hi:
        return mid

    s = Solver()
    r = Real("r")
    s.add(r > lo + eps * 0.5, r < hi - eps * 0.5)
    for t in sorted(tested):
        if lo < t < hi:
            s.add(r != t)
    if s.check() == sat:
        frac = s.model()[r].as_fraction()
        return round(float(frac), 4)
    return mid


class BoundaryDiscoveryEngine:
    """Refines numerical thresholds, caps, piecewise tiers, operators, and intervals."""

    def __init__(
        self,
        *,
        continuous_eps: float = 0.01,
        max_probes_per_bracket: int = 16,
    ) -> None:
        self._eps = continuous_eps
        self._max_probes = max_probes_per_bracket

    async def refine_bracket(
        self,
        *,
        field_name: str,
        target_endpoint: str,
        low_sample: BoundarySample,
        high_sample: BoundarySample,
        probe_fn: NumericProbeFn,
        cache: dict[float, BoundarySample],
        boundary_kind: str = "threshold",
        is_integer: bool = False,
        budget_remaining: int = 16,
    ) -> IRBoundaryInterval:
        """Narrow a bracketing pair `(lo, hi)` via adaptive binary search & edge checks."""
        lo_s, hi_s = low_sample, high_sample
        probes_used = 0
        budget = min(self._max_probes, budget_remaining)
        tol = 1.0 if is_integer else max(self._eps * 2.0, 0.02)

        async def _query(val: float) -> BoundarySample:
            nonlocal probes_used
            key = float(int(val)) if is_integer else round(float(val), 4)
            if key in cache:
                return cache[key]
            probes_used += 1
            out, st = await probe_fn(key)
            s = BoundarySample(
                x=key,
                status_code=st,
                output=out,
                regime=classify_observation_regime(key, out, st),
            )
            cache[key] = s
            return s

        while (hi_s.x - lo_s.x) > tol and probes_used < budget:
            cand = z3_interior_probe(
                lo_s.x,
                hi_s.x,
                tested=set(cache.keys()),
                is_integer=is_integer,
                eps=self._eps,
            )
            if cand <= lo_s.x or cand >= hi_s.x:
                cand = (
                    float((int(lo_s.x) + int(hi_s.x)) // 2)
                    if is_integer
                    else round((lo_s.x + hi_s.x) / 2.0, 4)
                )
            if cand <= lo_s.x or cand >= hi_s.x:
                break
            mid_s = await _query(cand)
            if _same_pricing_family(lo_s.regime, mid_s.regime, lo_s.x, mid_s.x):
                lo_s = mid_s
            else:
                hi_s = mid_s

        # Determine exact inclusive vs exclusive operator around clean candidates when resolved
        resolved_exact = False
        operator = "unresolved"
        resolved_val: float | None = None

        if is_integer:
            if int(hi_s.x) - int(lo_s.x) <= 1:
                resolved_exact = True
                if lo_s.regime[0] == "accepted" and hi_s.regime[0] == "rejected":
                    operator = "<="
                    resolved_val = float(int(lo_s.x))
                elif lo_s.regime[0] == "rejected" and hi_s.regime[0] == "accepted":
                    operator = ">="
                    resolved_val = float(int(hi_s.x))
                else:
                    operator = ">="
                    resolved_val = float(int(hi_s.x))
        else:
            # Check clean rounded anchor between [lo_s.x, hi_s.x] for inclusive >= vs exclusive >
            anchor_candidates = sorted(
                {
                    round(hi_s.x, 2),
                    round(lo_s.x, 2),
                    float(math.floor(hi_s.x)),
                    float(math.ceil(lo_s.x)),
                }
            )
            valid_anchors = [
                a for a in anchor_candidates if lo_s.x - self._eps <= a <= hi_s.x + self._eps
            ]
            # Test clean boundary candidate (e.g., 65.0) and neighbor (65.0 - eps or 65.0 + eps)
            if valid_anchors and probes_used + 2 <= budget and (hi_s.x - lo_s.x) <= 1.0:
                b = min(
                    valid_anchors,
                    key=lambda v: (
                        0
                        if abs(v - round(v)) < 1e-6
                        else (1 if abs(v - round(v, 1)) < 1e-6 else 2),
                        abs(v - (lo_s.x + hi_s.x) / 2.0),
                    ),
                )
                s_at_b = await _query(b)
                if _same_pricing_family(s_at_b.regime, hi_s.regime, s_at_b.x, hi_s.x):
                    # High regime holds at b -> check b - eps
                    s_below = await _query(round(b - self._eps, 4))
                    if _same_pricing_family(s_below.regime, lo_s.regime, s_below.x, lo_s.x):
                        lo_s = s_below
                        hi_s = s_at_b
                        resolved_exact = True
                        operator = "<" if hi_s.regime[0] == "rejected" else ">="
                        resolved_val = b
                else:
                    # Low regime holds at b -> check b + eps
                    s_above = await _query(round(b + self._eps, 4))
                    if _same_pricing_family(s_above.regime, hi_s.regime, s_above.x, hi_s.x):
                        lo_s = s_at_b
                        hi_s = s_above
                        resolved_exact = True
                        operator = "<=" if lo_s.regime[0] == "accepted" else ">"
                        resolved_val = b

            if not resolved_exact and (hi_s.x - lo_s.x) <= tol:
                resolved_exact = True
                if hi_s.regime[0] == "rejected":
                    operator = "<="
                    resolved_val = round(lo_s.x, 4)
                else:
                    operator = ">="
                    resolved_val = round(hi_s.x, 4)

        inferred_rate: float | None = None
        inferred_fixed: float | None = None
        if hi_s.regime[0] == "positive_discount":
            inferred_rate = float(hi_s.regime[1])
            # Check whether constant fixed amount vs proportional rate across high samples
            high_pts = [
                s for s in cache.values() if s.x >= hi_s.x and s.regime[0] == "positive_discount"
            ]
            if len(high_pts) >= 2:
                rates = [
                    round(float(s.output.get("discount", 0.0)) / max(s.x, 1e-6), 4)
                    for s in high_pts
                ]
                amts = [round(float(s.output.get("discount", 0.0)), 2) for s in high_pts]
                if len(set(amts)) == 1 and len(set(rates)) > 1:
                    inferred_fixed = amts[0]
                    inferred_rate = None

        b_kind = boundary_kind
        if lo_s.regime[0] == "rejected" and hi_s.regime[0] != "rejected":
            b_kind = "minimum"
        elif lo_s.regime[0] != "rejected" and hi_s.regime[0] == "rejected":
            b_kind = "cap" if is_integer else "maximum"

        return IRBoundaryInterval(
            field_name=field_name,
            target_endpoint=target_endpoint,
            boundary_kind=b_kind,  # type: ignore[arg-type]
            lower_bound=round(lo_s.x, 4),
            upper_bound=round(hi_s.x, 4),
            operator=operator,  # type: ignore[arg-type]
            resolved_value=resolved_val,
            resolved_exact=resolved_exact,
            resolution_tolerance=tol,
            probes_used=probes_used,
            inferred_rate=inferred_rate,
            inferred_fixed_amount=inferred_fixed,
        )

    async def discover_from_observations(
        self,
        *,
        field_name: str,
        target_endpoint: str,
        initial_observations: list[tuple[float, dict[str, Any], int]],
        probe_fn: NumericProbeFn,
        is_integer: bool = False,
        total_budget: int = 20,
    ) -> tuple[list[IRBoundaryInterval], list[IRUnknown], list[BoundarySample]]:
        """Discover all transitions/boundaries across a scalar axis and expose unresolved gaps."""
        cache: dict[float, BoundarySample] = {}
        for x_val, out, st in initial_observations:
            k = float(int(x_val)) if is_integer else round(float(x_val), 4)
            cache[k] = BoundarySample(
                x=k,
                status_code=st,
                output=out,
                regime=classify_observation_regime(k, out, st),
            )

        sorted_pts = sorted(cache.values(), key=lambda s: s.x)
        intervals: list[IRBoundaryInterval] = []
        unknowns: list[IRUnknown] = []
        probes_spent = 0

        for idx in range(len(sorted_pts) - 1):
            left, right = sorted_pts[idx], sorted_pts[idx + 1]
            if not _same_pricing_family(left.regime, right.regime, left.x, right.x):
                rem = total_budget - probes_spent
                if rem <= 0:
                    unknowns.append(
                        IRUnknown(
                            area=f"boundary:{target_endpoint}:{field_name}",
                            description=(
                                f"Discontinuity bracket [{left.x}, {right.x}] could not be refined "
                                "because boundary probe budget was exhausted."
                            ),
                            reason="budget_exhausted",
                            candidate_hypotheses=[
                                f"{field_name} transition in [{left.x}, {right.x}]"
                            ],
                        )
                    )
                    intervals.append(
                        IRBoundaryInterval(
                            field_name=field_name,
                            target_endpoint=target_endpoint,
                            boundary_kind="threshold",
                            lower_bound=round(left.x, 4),
                            upper_bound=round(right.x, 4),
                            operator="unresolved",
                            resolved_exact=False,
                        )
                    )
                    continue

                b_kind = (
                    "piecewise_tier"
                    if (
                        left.regime[0] == "positive_discount"
                        and right.regime[0] == "positive_discount"
                    )
                    else "threshold"
                )
                iv = await self.refine_bracket(
                    field_name=field_name,
                    target_endpoint=target_endpoint,
                    low_sample=left,
                    high_sample=right,
                    probe_fn=probe_fn,
                    cache=cache,
                    boundary_kind=b_kind,
                    is_integer=is_integer,
                    budget_remaining=rem,
                )
                probes_spent += iv.probes_used
                intervals.append(iv)
                if not iv.resolved_exact:
                    unknowns.append(
                        IRUnknown(
                            area=f"boundary:{target_endpoint}:{field_name}",
                            description=(
                                f"Boundary for '{field_name}' narrowed only to interval "
                                f"[{iv.lower_bound}, {iv.upper_bound}] "
                                f"(width={round(iv.upper_bound - iv.lower_bound, 4)})."
                            ),
                            reason="budget_exhausted",
                            candidate_hypotheses=[
                                f"{field_name} >= {iv.lower_bound}",
                                f"{field_name} >= {iv.upper_bound}",
                            ],
                        )
                    )

        # Infer rounding mode if a linear positive rate regime exists with spare budget
        final_samples = sorted(cache.values(), key=lambda s: s.x)
        if not is_integer and probes_spent < total_budget:
            pos_iv = next((iv for iv in intervals if iv.inferred_rate and iv.resolved_exact), None)
            if pos_iv is not None and pos_iv.resolved_value is not None:
                frac_x = round(pos_iv.resolved_value + 2.33, 2)
                if frac_x not in cache:
                    out_f, st_f = await probe_fn(frac_x)
                    cache[frac_x] = BoundarySample(
                        x=frac_x,
                        status_code=st_f,
                        output=out_f,
                        regime=classify_observation_regime(frac_x, out_f, st_f),
                    )
                    if st_f < 400 and "discount" in out_f and pos_iv.inferred_rate:
                        disc_obs = float(out_f["discount"])
                        raw = frac_x * pos_iv.inferred_rate
                        flr = math.floor(raw * 100.0) / 100.0
                        rnd = round(raw, 2)
                        if abs(disc_obs - flr) < 1e-6 and abs(flr - rnd) > 1e-6:
                            pos_iv.rounding_mode = "floor_2dp"
                        else:
                            pos_iv.rounding_mode = "round_2dp"
                final_samples = sorted(cache.values(), key=lambda s: s.x)

        return intervals, unknowns, final_samples

    @staticmethod
    def build_rule_spec_from_intervals(
        *,
        intervals: list[IRBoundaryInterval],
        samples: list[BoundarySample],
        is_integer: bool = False,
    ) -> ExecutableRuleSpec | None:
        """Synthesize an accurate `ExecutableRuleSpec` from discovered intervals and samples."""
        if not intervals:
            return None

        if is_integer:
            caps = [iv for iv in intervals if iv.boundary_kind == "cap" and iv.resolved_value]
            mins = [iv for iv in intervals if iv.boundary_kind == "minimum" and iv.resolved_value]
            params: dict[str, Any] = {}
            if caps and caps[0].resolved_value is not None:
                params["max_stock"] = int(caps[0].resolved_value)
                params["inclusive"] = caps[0].operator == "<="
            if mins and mins[0].resolved_value is not None:
                params["min_stock"] = int(mins[0].resolved_value)
            if params:
                return ExecutableRuleSpec(rule_kind="inventory_cap", params=params)

        discount_ivs = [
            iv
            for iv in intervals
            if iv.boundary_kind in {"threshold", "piecewise_tier"}
            and (iv.inferred_rate is not None or iv.inferred_fixed_amount is not None)
        ]
        if len(discount_ivs) >= 2 and all(iv.inferred_rate is not None for iv in discount_ivs):
            tiers = [
                {
                    "min_spend": (
                        iv.resolved_value
                        if iv.resolved_value is not None
                        else round((iv.lower_bound + iv.upper_bound) / 2.0, 2)
                    ),
                    "rate": float(iv.inferred_rate or 0.0),
                }
                for iv in sorted(discount_ivs, key=lambda x: x.lower_bound)
            ]
            return ExecutableRuleSpec(rule_kind="tiered_discount", params={"tiers": tiers})

        if len(discount_ivs) == 1:
            iv = discount_ivs[0]
            thr = iv.resolved_value if iv.resolved_value is not None else round(iv.upper_bound, 2)
            params = {
                "min_spend": thr,
                "inclusive": iv.operator != ">",
                "rounding": iv.rounding_mode,
            }
            if iv.inferred_fixed_amount is not None:
                params["discount_amount"] = iv.inferred_fixed_amount
            elif iv.inferred_rate is not None:
                params["rate"] = iv.inferred_rate
            return ExecutableRuleSpec(rule_kind="threshold_discount", params=params)

        # Continuous rejection bounds (minimum / maximum)
        accepted = [s for s in samples if s.regime[0] != "rejected"]
        if intervals and accepted:
            clauses: list[str] = []
            for iv in intervals:
                b_val = iv.resolved_value if iv.resolved_value is not None else iv.lower_bound
                if iv.operator in {">=", ">", "<=", "<"}:
                    clauses.append(f"{iv.field_name} {iv.operator} {b_val}")
            if clauses:
                return ExecutableRuleSpec(
                    rule_kind="constraint_guard",
                    expression=" and ".join(clauses),
                )

        return None

    @staticmethod
    def generate_boundary_verification_inputs(
        intervals: list[IRBoundaryInterval], *, is_integer: bool = False
    ) -> list[dict[str, float | int]]:
        """Generate boundary-straddling probes around each discovered cutoff for verification."""
        probes: list[dict[str, float | int]] = []
        seen: set[tuple[str, float]] = set()
        for iv in intervals:
            center = (
                iv.resolved_value
                if iv.resolved_value is not None
                else round((iv.lower_bound + iv.upper_bound) / 2.0, 2)
            )
            deltas = (-1, 0, 1) if is_integer else (-1.0, -0.01, 0.0, 0.01, 1.0)
            for d in deltas:
                val: float | int = int(center + d) if is_integer else round(center + d, 2)
                if val >= 0 and (iv.field_name, float(val)) not in seen:
                    seen.add((iv.field_name, float(val)))
                    probes.append({iv.field_name: val})
        return probes
