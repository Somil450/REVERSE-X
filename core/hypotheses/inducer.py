"""Open-ended, data-driven hypothesis induction from arbitrary observed I/O pairs."""

from typing import Any

from core.domain.scare import ExecutableRuleSpec, Hypothesis
from core.hypotheses.executable import canonical_outcome_key, predict_rule_output
from core.learning.arithmetic_inference import ArithmeticInferenceEngine


def induce_hypotheses_from_observations(
    *,
    rule_target: str,
    observations: list[dict[str, Any]],
    evidence_refs: list[str] | None = None,
) -> list[Hypothesis]:
    """Synthesize competing executable hypotheses directly from observed data.

    Never relies on benchmark-specific constants: fits rates, fees, thresholds,
    piecewise tiers, integer caps, and state guards directly from observed points.
    """
    refs = list(evidence_refs or [])
    if not observations:
        return []

    candidates: list[Hypothesis] = []
    seen_sigs: set[str] = set()

    def _add(name: str, desc: str, spec: ExecutableRuleSpec) -> None:
        # Filter out candidates that already contradict any observed sample
        for obs in observations:
            inp = obs.get("inputs", {})
            out = obs.get("output", {})
            status = int(obs.get("status_code", 200))
            pred = predict_rule_output(spec, inp)
            pred_status = int(pred.get("status_code", 200))
            if pred_status != status:
                return
            if isinstance(out, dict):
                for k, v in pred.items():
                    if k in out and out[k] != v:
                        return
        sig = f"{spec.rule_kind}:{canonical_outcome_key(spec.params)}:{spec.expression}"
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            candidates.append(
                Hypothesis(
                    rule_target=rule_target,
                    name=name,
                    description=desc,
                    rule_spec=spec,
                    source="deterministic_template",
                    evidence_refs=refs,
                )
            )

    # 1. Numeric pricing/discount/fee induction from (subtotal/amount -> discount/fee/total)
    numeric_pts: list[tuple[float, float, float | None]] = []
    for obs in observations:
        inp = obs.get("inputs", {})
        out = obs.get("output", {})
        if not isinstance(out, dict):
            continue
        x_val = inp.get("subtotal", inp.get("amount"))
        if isinstance(x_val, (int, float)) and ("discount" in out or "fee" in out):
            disc = out.get("discount")
            fee = out.get("fee")
            if isinstance(disc, (int, float)):
                numeric_pts.append((float(x_val), float(disc), None))
            elif isinstance(fee, (int, float)):
                numeric_pts.append((float(x_val), 0.0, float(fee)))

    if numeric_pts:
        numeric_pts.sort(key=lambda t: t[0])
        # Flat fee hypothesis
        fees = {p[2] for p in numeric_pts if p[2] is not None}
        if len(fees) == 1:
            fee_val = next(iter(fees))
            _add(
                f"Induced flat fee ${fee_val}",
                f"Adds flat fee of {fee_val}",
                ExecutableRuleSpec(rule_kind="flat_fee", params={"fee": fee_val}),
            )

        # Positive rate ratios observed (y / x)
        nonzero_pts = [(x, d) for x, d, _ in numeric_pts if x > 0 and d > 0]
        zero_pts = [x for x, d, _ in numeric_pts if d == 0]
        observed_rates = sorted({round(d / x, 4) for x, d in nonzero_pts})

        if not nonzero_pts and zero_pts:
            # All observed points had zero discount: propose null rule AND higher-threshold probes
            max_z = max(zero_pts)
            _add(
                "Induced no-discount baseline (0%)",
                "Zero discount across observed region",
                ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.0}),
            )
            for delta in (20.0, 35.0, 60.0):
                thr = round(max_z + delta, 2)
                _add(
                    f"Exploratory threshold >= {thr} fixed $10",
                    f"Hypothesizes fixed discount starting above observed zero max {max_z}",
                    ExecutableRuleSpec(
                        rule_kind="threshold_discount",
                        params={"min_spend": thr, "discount_amount": 10.0},
                    ),
                )
                _add(
                    f"Exploratory threshold >= {thr} at 10%",
                    f"Hypothesizes 10% discount starting above observed zero max {max_z}",
                    ExecutableRuleSpec(
                        rule_kind="threshold_discount",
                        params={"min_spend": thr, "rate": 0.10},
                    ),
                )

        # Generalized Decimal rounding inference over observed proportional points
        arith = ArithmeticInferenceEngine()
        best_rnd = "round_half_even"
        best_prec = 2
        if nonzero_pts:
            r_obs = [(x, round(d / x, 4), d) for x, d in nonzero_pts if x > 0]
            ares = arith.evaluate_observations(rate_observations=r_obs)
            best_rnd = ares.inferred_mode
            best_prec = ares.inferred_precision

        for rate in observed_rates:
            _add(
                f"Induced flat rate {rate * 100:.2f}%",
                f"Percentage discount at observed rate {rate:.4f} ({best_rnd})",
                ExecutableRuleSpec(
                    rule_kind="percentage_discount",
                    params={"rate": rate, "rounding": best_rnd, "precision": best_prec},
                ),
            )

        # Threshold discount hypotheses spanning the gap between max zero_pt and min nonzero_pt
        if nonzero_pts:
            min_pos_x = min(x for x, _ in nonzero_pts)
            max_zero_x = max(zero_pts) if zero_pts else 0.0
            threshold_guesses = sorted(
                {
                    round(min_pos_x, 2),
                    round((max_zero_x + min_pos_x) / 2.0, 2),
                    round(max_zero_x + 1.0, 2) if zero_pts else round(min_pos_x * 0.8, 2),
                }
            )
            fixed_amts = sorted({round(d, 2) for _, d in nonzero_pts})
            for thr in threshold_guesses:
                for rate in observed_rates:
                    _add(
                        f"Induced threshold >= {thr} at {rate * 100:.1f}%",
                        f"Applies {rate:.4f} discount when subtotal >= {thr}",
                        ExecutableRuleSpec(
                            rule_kind="threshold_discount",
                            params={
                                "min_spend": thr,
                                "rate": rate,
                                "rounding": best_rnd,
                                "precision": best_prec,
                            },
                        ),
                    )
                if len(fixed_amts) == 1:
                    amt = fixed_amts[0]
                    _add(
                        f"Induced threshold >= {thr} fixed ${amt}",
                        f"Applies fixed {amt} discount when subtotal >= {thr}",
                        ExecutableRuleSpec(
                            rule_kind="threshold_discount",
                            params={"min_spend": thr, "discount_amount": amt},
                        ),
                    )

        # Piecewise tiered discount induction when multiple distinct positive rates appear
        if len(observed_rates) >= 2:
            tier_map: dict[float, float] = {}
            for x, d in nonzero_pts:
                r = round(d / x, 4)
                if r not in tier_map.values():
                    tier_map[x] = r
            tiers = [{"min_spend": mx, "rate": rt} for mx, rt in sorted(tier_map.items())]
            _add(
                f"Induced {len(tiers)}-tier discount",
                f"Piecewise tiered pricing {tiers}",
                ExecutableRuleSpec(
                    rule_kind="tiered_discount",
                    params={"tiers": tiers, "rounding": best_rnd, "precision": best_prec},
                ),
            )

        # Exploratory upper-tier candidate above max observed subtotal so SCARE probes upper range
        if nonzero_pts:
            max_obs_x = max(x for x, _ in nonzero_pts)
            top_rate = round(nonzero_pts[-1][1] / max(nonzero_pts[-1][0], 1e-6), 4)
            upper_thr = round(max_obs_x * 1.4, 2)
            _add(
                f"Exploratory upper tier >= {upper_thr}",
                f"Hypothesizes higher discount tier above {upper_thr}",
                ExecutableRuleSpec(
                    rule_kind="tiered_discount",
                    params={
                        "tiers": [
                            {"min_spend": round(min_pos_x, 2), "rate": top_rate},
                            {"min_spend": upper_thr, "rate": round(min(0.5, top_rate + 0.08), 4)},
                        ],
                        "rounding": best_rnd,
                        "precision": best_prec,
                    },
                ),
            )

    # 2. Two-sided integer capacity/cap induction from accepted vs rejected quantities
    ok_qs = [
        int(obs["inputs"].get("qty", obs["inputs"].get("quantity", 0)))
        for obs in observations
        if isinstance(obs.get("inputs"), dict)
        and ("qty" in obs["inputs"] or "quantity" in obs["inputs"])
        and int(obs.get("status_code", 200)) < 400
    ]
    bad_qs = [
        int(obs["inputs"].get("qty", obs["inputs"].get("quantity", 0)))
        for obs in observations
        if isinstance(obs.get("inputs"), dict)
        and ("qty" in obs["inputs"] or "quantity" in obs["inputs"])
        and int(obs.get("status_code", 200)) >= 400
    ]
    if ok_qs or bad_qs:
        min_ok = min(ok_qs) if ok_qs else 1
        max_ok = max(ok_qs) if ok_qs else 1
        below_bad = [q for q in bad_qs if ok_qs and q < min_ok]
        above_bad = [q for q in bad_qs if not ok_qs or q > max_ok]
        low_min = (max(below_bad) + 1) if below_bad else 1
        high_min = min_ok if ok_qs else 1
        low_cap = max_ok if ok_qs else 1
        high_cap = (min(above_bad) - 1) if above_bad else max(low_cap + 10, 20)
        if high_cap >= low_cap:
            lo_spans = sorted({low_min, high_min, *range(low_min, min(high_min + 1, low_min + 4))})
            hi_spans = sorted(
                {
                    low_cap,
                    (low_cap + high_cap) // 2,
                    high_cap,
                    *range(low_cap, min(high_cap + 1, low_cap + 8)),
                }
            )
            for lo_val in lo_spans:
                for cap in hi_spans:
                    if cap >= lo_val:
                        _add(
                            f"Induced range [{lo_val}, {cap}]",
                            f"Accepts quantity in [{lo_val}, {cap}]",
                            ExecutableRuleSpec(
                                rule_kind="inventory_cap",
                                params={"min_stock": lo_val, "max_stock": cap},
                            ),
                        )

    # 3. State-guard induction from observed state transitions
    allowed_states: list[str] = []
    rejected_states: set[str] = set()
    next_state = "ACTIVE"
    for obs in observations:
        inp = obs.get("inputs", {})
        out = obs.get("output", {})
        if isinstance(inp, dict) and "current_state" in inp:
            st = str(inp["current_state"])
            if int(obs.get("status_code", 200)) < 400:
                if st not in allowed_states:
                    allowed_states.append(st)
                if isinstance(out, dict) and out.get("next_state"):
                    next_state = str(out["next_state"])
            else:
                rejected_states.add(st)

    if allowed_states or rejected_states:
        base_allowed = sorted(allowed_states)
        _add(
            f"Induced state guard ({base_allowed})",
            f"Allows transitions from {base_allowed} -> {next_state}",
            ExecutableRuleSpec(
                rule_kind="state_guard",
                params={"allowed_from": base_allowed, "next_state": next_state},
            ),
        )
        # Emit single-state exploratory supersets for common lifecycle states not yet tested
        tested_states = set(allowed_states) | rejected_states
        for cand_st in (
            "DRAFT",
            "QUEUED",
            "TODO",
            "HOLD",
            "IN_PROGRESS",
            "REVIEW",
            "VERIFIED",
            "APPROVED",
            "DONE",
        ):
            if cand_st not in tested_states:
                expanded = sorted({*base_allowed, cand_st})
                _add(
                    f"Exploratory state guard ({expanded})",
                    f"Tests whether transition is also allowed from {cand_st}",
                    ExecutableRuleSpec(
                        rule_kind="state_guard",
                        params={"allowed_from": expanded, "next_state": next_state},
                    ),
                )

    return candidates
