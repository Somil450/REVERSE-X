"""General-purpose numerical boundary discovery engine using binary search and Z3."""

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from z3 import Int, Real, Solver, sat

from core.domain.behavior import IRBoundaryInterval, IRUnknown
from core.domain.scare import ExecutableRuleSpec
from core.learning.arithmetic_inference import ArithmeticInferenceEngine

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
    if (hi - lo) <= 8.0:
        clean_cands = [
            float(k)
            for k in range(math.floor(lo) + 1, math.ceil(hi) + 1)
            if lo + eps <= float(k) <= hi - eps and float(k) not in tested
        ]
        if clean_cands:
            return min(clean_cands, key=lambda c: abs(c - mid))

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

        anchor_reserve = (
            2
            if (not is_integer and budget >= 6)
            else (1 if (not is_integer and budget >= 4) else 0)
        )
        while (hi_s.x - lo_s.x) > tol and probes_used < max(1, budget - anchor_reserve):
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
            # Check clean rounded anchors inside [lo_s.x, hi_s.x] for >= vs >
            anchor_candidates = sorted(
                {
                    round(hi_s.x, 2),
                    round(lo_s.x, 2),
                    round((lo_s.x + hi_s.x) / 2.0, 1),
                    float(math.floor(hi_s.x)),
                    float(math.ceil(lo_s.x)),
                }
            )
            valid_anchors = [
                a for a in anchor_candidates if lo_s.x - self._eps <= a <= hi_s.x + self._eps
            ]
            if valid_anchors and probes_used < budget and (hi_s.x - lo_s.x) <= 2.0:
                b = min(
                    valid_anchors,
                    key=lambda v: (
                        0 if round(v, 4) in cache else 1,
                        0
                        if abs(v - round(v)) < 1e-6
                        else (1 if abs(v - round(v, 1)) < 1e-6 else 2),
                        abs(v - (lo_s.x + hi_s.x) / 2.0),
                    ),
                )
                need_b = 0 if round(b, 4) in cache else 1
                if probes_used + need_b + 1 <= budget:
                    s_at_b = await _query(b)
                    if _same_pricing_family(s_at_b.regime, hi_s.regime, s_at_b.x, hi_s.x):
                        below_k = round(b - self._eps, 4)
                        if probes_used + (0 if below_k in cache else 1) <= budget:
                            s_below = await _query(below_k)
                            if _same_pricing_family(s_below.regime, lo_s.regime, s_below.x, lo_s.x):
                                lo_s = s_below
                                hi_s = s_at_b
                                resolved_exact = True
                                operator = "<" if hi_s.regime[0] == "rejected" else ">="
                                resolved_val = b
                    else:
                        above_k = round(b + self._eps, 4)
                        if probes_used + (0 if above_k in cache else 1) <= budget:
                            s_above = await _query(above_k)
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
            high_pts = [
                s for s in cache.values() if s.x >= hi_s.x and s.regime[0] == "positive_discount"
            ]
            same_family_pts = [
                s for s in high_pts if _same_pricing_family(hi_s.regime, s.regime, hi_s.x, s.x)
            ]
            cand_rates = sorted(
                {
                    round(float(s.regime[1]), prec)
                    for s in (same_family_pts or [hi_s])
                    for prec in (2, 3, 4)
                },
                key=lambda r: (
                    sum(
                        abs(round(s.x * r, 2) - float(s.output.get("discount", 0.0))) > 0.01
                        for s in (same_family_pts or [hi_s])
                    ),
                    len(f"{r:.4f}".rstrip("0").rstrip(".")),
                    sum(
                        abs(s.x * r - float(s.output.get("discount", 0.0)))
                        for s in (same_family_pts or [hi_s])
                    ),
                ),
            )
            inferred_rate = cand_rates[0] if cand_rates else float(hi_s.regime[1])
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
        """Discover two-sided/disjoint boundaries, arithmetic rounding, and unresolved gaps."""
        cache: dict[float, BoundarySample] = {}
        for x_val, out, st in initial_observations:
            k = float(int(x_val)) if is_integer else round(float(x_val), 4)
            cache[k] = BoundarySample(
                x=k,
                status_code=st,
                output=out,
                regime=classify_observation_regime(k, out, st),
            )

        intervals: list[IRBoundaryInterval] = []
        unknowns: list[IRUnknown] = []
        probes_spent = 0

        async def _probe_cached(x_val: float) -> BoundarySample:
            nonlocal probes_spent
            k = float(int(x_val)) if is_integer else round(float(x_val), 4)
            if k in cache:
                return cache[k]
            probes_spent += 1
            out, st = await probe_fn(k)
            s = BoundarySample(
                x=k,
                status_code=st,
                output=out,
                regime=classify_observation_regime(k, out, st),
            )
            cache[k] = s
            return s

        # Ensure two-sided coverage on integer/rejection axes when left or right tail is unprobed
        has_rejection = any(s.regime[0] == "rejected" for s in cache.values())
        accepted_pts = sorted(s.x for s in cache.values() if s.regime[0] != "rejected")
        if (is_integer or has_rejection) and accepted_pts and probes_spent + 2 <= total_budget:
            min_acc = accepted_pts[0]
            max_acc = accepted_pts[-1]
            left_rejected = any(s.x < min_acc and s.regime[0] == "rejected" for s in cache.values())
            if not left_rejected and min_acc > (1.0 if is_integer else 0.0):
                await _probe_cached(1.0 if is_integer else 0.0)
            right_rejected = any(
                s.x > max_acc and s.regime[0] == "rejected" for s in cache.values()
            )
            if not right_rejected and probes_spent + 1 <= total_budget:
                hi_probe = (
                    float(int(max(max_acc * 2, max_acc + 8)))
                    if is_integer
                    else max(max_acc * 2, max_acc + 25.0)
                )
                await _probe_cached(hi_probe)

        sorted_pts = sorted(cache.values(), key=lambda s: s.x)
        discontinuity_pairs = [
            (sorted_pts[idx], sorted_pts[idx + 1])
            for idx in range(len(sorted_pts) - 1)
            if not _same_pricing_family(
                sorted_pts[idx].regime,
                sorted_pts[idx + 1].regime,
                sorted_pts[idx].x,
                sorted_pts[idx + 1].x,
            )
        ]
        reserve_for_arith = 2 if (not is_integer and total_budget >= 14) else 0
        for b_idx, (left, right) in enumerate(discontinuity_pairs):
            rem = max(0, total_budget - reserve_for_arith - probes_spent)
            remaining_brackets = len(discontinuity_pairs) - b_idx
            per_bracket_budget = rem // remaining_brackets if remaining_brackets > 0 else rem
            if rem <= 0:
                unknowns.append(
                    IRUnknown(
                        area=f"boundary:{target_endpoint}:{field_name}",
                        description=(
                            f"Discontinuity bracket [{left.x}, {right.x}] could not be refined "
                            "because boundary probe budget was exhausted."
                        ),
                        reason="budget_exhausted",
                        candidate_hypotheses=[f"{field_name} transition in [{left.x}, {right.x}]"],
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
                    left.regime[0] == "positive_discount" and right.regime[0] == "positive_discount"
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
                budget_remaining=max(per_bracket_budget, 1),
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

        # Generalized Decimal rounding & precision discrimination for proportional rates
        final_samples = sorted(cache.values(), key=lambda s: s.x)
        if not is_integer and probes_spent < total_budget:
            rate_ivs = [
                iv
                for iv in intervals
                if iv.inferred_rate is not None and iv.inferred_rate > 0 and iv.resolved_exact
            ]
            if rate_ivs:
                arith_engine = ArithmeticInferenceEngine()
                rate_obs: list[tuple[float, float, float]] = []
                # Collect (x, rate, observed_discount) paired against matched interval rates
                ordered_rate_ivs = sorted(rate_ivs, key=lambda i: i.lower_bound)
                for samp in final_samples:
                    if samp.regime[0] != "positive_discount" or "discount" not in samp.output:
                        continue
                    matched_rate: float | None = None
                    for iv_r in reversed(ordered_rate_ivs):
                        thr = (
                            iv_r.resolved_value
                            if iv_r.resolved_value is not None
                            else iv_r.upper_bound
                        )
                        ok_iv = (samp.x >= thr) if iv_r.operator != ">" else (samp.x > thr)
                        if ok_iv and iv_r.inferred_rate is not None:
                            matched_rate = iv_r.inferred_rate
                            break
                    if matched_rate is not None:
                        rate_obs.append((samp.x, matched_rate, float(samp.output["discount"])))

                arith_res = arith_engine.evaluate_observations(rate_observations=rate_obs)
                probe_budget = min(4, total_budget - probes_spent)
                arith_probes = 0
                while (
                    arith_res.is_ambiguous
                    and arith_res.distinguishing_probes
                    and arith_probes < probe_budget
                ):
                    p_x = arith_res.distinguishing_probes[0]
                    if p_x in cache:
                        next_cand = next(
                            (c for c in arith_res.distinguishing_probes if c not in cache), None
                        )
                        if next_cand is None:
                            break
                        p_x = next_cand
                    arith_probes += 1
                    s_arith = await _probe_cached(p_x)
                    if s_arith.regime[0] == "positive_discount" and "discount" in s_arith.output:
                        m_rate = rate_ivs[0].inferred_rate or float(s_arith.regime[1])
                        for iv_r in reversed(ordered_rate_ivs):
                            thr = (
                                iv_r.resolved_value
                                if iv_r.resolved_value is not None
                                else iv_r.upper_bound
                            )
                            ok_iv = (p_x >= thr) if iv_r.operator != ">" else (p_x > thr)
                            if ok_iv and iv_r.inferred_rate is not None:
                                m_rate = iv_r.inferred_rate
                                break
                        rate_obs.append((p_x, m_rate, float(s_arith.output["discount"])))
                        arith_res = arith_engine.evaluate_observations(rate_observations=rate_obs)

                for iv_r in rate_ivs:
                    iv_r.rounding_mode = arith_res.inferred_mode
                    iv_r.rounding_precision = arith_res.inferred_precision
                # Emit arithmetic unknown only if rounding ambiguity was budget-blocked
                non_eq_modes = [h.rounding_mode for h in arith_res.surviving_modes]
                if (
                    arith_res.is_ambiguous
                    and len(non_eq_modes) > 1
                    and probes_spent >= total_budget
                ):
                    unknowns.append(
                        IRUnknown(
                            area=f"arithmetic:{target_endpoint}:{field_name}",
                            description=(
                                f"Multiple Decimal rounding modes remain consistent: {non_eq_modes}"
                            ),
                            reason="budget_exhausted",
                            candidate_hypotheses=[
                                f"{h.rounding_mode}(p={h.precision})"
                                for h in arith_res.surviving_modes
                            ],
                        )
                    )
                final_samples = sorted(cache.values(), key=lambda s: s.x)

        return intervals, unknowns, final_samples

    @staticmethod
    def build_rule_spec_from_intervals(
        *,
        intervals: list[IRBoundaryInterval],
        samples: list[BoundarySample],
        is_integer: bool = False,
    ) -> ExecutableRuleSpec | None:
        """Synthesize an `ExecutableRuleSpec` supporting two-sided/disjoint & Decimal rules."""
        if not intervals:
            return None

        accepted = sorted(s.x for s in samples if s.regime[0] != "rejected")
        rej_ivs = sorted(
            [iv for iv in intervals if iv.boundary_kind in {"minimum", "cap", "maximum"}],
            key=lambda i: i.lower_bound,
        )

        if is_integer or (
            rej_ivs and all(s.regime[0] in {"accepted", "rejected"} for s in samples)
        ):
            # Check for multiple disjoint intervals vs single 2-sided/1-sided constraint
            mins = [
                iv
                for iv in rej_ivs
                if iv.boundary_kind == "minimum" and iv.resolved_value is not None
            ]
            maxs = [
                iv
                for iv in rej_ivs
                if iv.boundary_kind in {"cap", "maximum"} and iv.resolved_value is not None
            ]
            if len(mins) >= 2 and len(maxs) >= 2 and len(mins) == len(maxs):
                disjoint = []
                for iv_lo, iv_hi in zip(mins, maxs, strict=True):
                    disjoint.append(
                        [
                            iv_lo.resolved_value,
                            iv_hi.resolved_value,
                            iv_lo.operator == ">=",
                            iv_hi.operator == "<=",
                        ]
                    )
                return ExecutableRuleSpec(
                    rule_kind="inventory_cap",
                    params={"intervals": disjoint},
                )

            if is_integer and (mins or maxs):
                params_i: dict[str, Any] = {}
                if maxs and maxs[0].resolved_value is not None:
                    params_i["max_stock"] = int(maxs[0].resolved_value)
                    params_i["inclusive"] = maxs[0].operator == "<="
                elif accepted and any(
                    s.regime[0] == "rejected" and s.x > max(accepted) for s in samples
                ):
                    params_i["max_stock"] = int(max(accepted))
                if mins and mins[0].resolved_value is not None:
                    params_i["min_stock"] = int(mins[0].resolved_value)
                    params_i["inclusive_min"] = mins[0].operator == ">="
                elif accepted and not mins:
                    params_i["min_stock"] = 1
                if "max_stock" in params_i or "min_stock" in params_i:
                    if "max_stock" not in params_i:
                        params_i["max_stock"] = int(max(max(accepted) if accepted else 10, 1000))
                    if "min_stock" not in params_i:
                        params_i["min_stock"] = 1
                    return ExecutableRuleSpec(rule_kind="inventory_cap", params=params_i)

        discount_ivs = [
            iv
            for iv in intervals
            if iv.boundary_kind in {"threshold", "piecewise_tier"}
            and (iv.inferred_rate is not None or iv.inferred_fixed_amount is not None)
        ]
        if len(discount_ivs) >= 2 and all(iv.inferred_rate is not None for iv in discount_ivs):
            ordered_d = sorted(discount_ivs, key=lambda x: x.lower_bound)
            tiers = [
                {
                    "min_spend": (
                        iv.resolved_value
                        if iv.resolved_value is not None
                        else round((iv.lower_bound + iv.upper_bound) / 2.0, 2)
                    ),
                    "rate": float(iv.inferred_rate or 0.0),
                    "inclusive": iv.operator != ">",
                }
                for iv in ordered_d
            ]
            rnd_mode = ordered_d[0].rounding_mode
            rnd_prec = ordered_d[0].rounding_precision
            return ExecutableRuleSpec(
                rule_kind="tiered_discount",
                params={"tiers": tiers, "rounding": rnd_mode, "precision": rnd_prec},
            )

        if len(discount_ivs) == 1:
            iv = discount_ivs[0]
            thr = iv.resolved_value if iv.resolved_value is not None else round(iv.upper_bound, 2)
            params: dict[str, Any] = {
                "min_spend": thr,
                "inclusive": iv.operator != ">",
                "rounding": iv.rounding_mode,
                "precision": iv.rounding_precision,
            }
            if iv.inferred_fixed_amount is not None:
                params["discount_amount"] = iv.inferred_fixed_amount
            elif iv.inferred_rate is not None:
                params["rate"] = iv.inferred_rate
            return ExecutableRuleSpec(rule_kind="threshold_discount", params=params)

        # General continuous or mixed two-sided/disjoint rejection bounds
        if rej_ivs and accepted:
            clauses: list[str] = []
            if len(rej_ivs) >= 2 and len([i for i in rej_ivs if i.boundary_kind == "minimum"]) >= 2:
                mins_c = [i for i in rej_ivs if i.boundary_kind == "minimum"]
                maxs_c = [i for i in rej_ivs if i.boundary_kind in {"cap", "maximum"}]
                if len(mins_c) == len(maxs_c):
                    or_parts = [
                        f"({a.field_name} {a.operator} {a.resolved_value} and "
                        f"{b.field_name} {b.operator} {b.resolved_value})"
                        for a, b in zip(mins_c, maxs_c, strict=True)
                        if a.resolved_value is not None and b.resolved_value is not None
                    ]
                    if or_parts:
                        return ExecutableRuleSpec(
                            rule_kind="constraint_guard",
                            expression=" or ".join(or_parts),
                        )
            for iv in rej_ivs:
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
