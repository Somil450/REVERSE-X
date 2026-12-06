"""Z3 SMT constraint solver for generating distinguishing experiments between hypotheses."""

from typing import Any

from z3 import And, Int, Real, Solver, sat

from core.domain.scare import CandidateExperiment, Hypothesis


class Z3DistinguishingSolver:
    """Uses Z3 to synthesize concrete test inputs that separate two competing hypotheses."""

    @staticmethod
    def find_distinguishing_experiment(
        h1: Hypothesis,
        h2: Hypothesis,
        *,
        endpoint: str,
        input_var: str = "subtotal",
        lower_bound: int = 0,
        upper_bound: int = 1000,
    ) -> CandidateExperiment | None:
        """Synthesize an input value where `h1` and `h2` predict different outcomes."""
        s1, s2 = h1.rule_spec, h2.rule_spec

        # 1. Threshold / numeric discount separation over Real/Int arithmetic
        if s1.rule_kind in {"threshold_discount", "percentage_discount", "tiered_discount"} and (
            s2.rule_kind in {"threshold_discount", "percentage_discount", "tiered_discount"}
        ):
            x = Real(input_var)
            solver = Solver()
            solver.add(x >= lower_bound, x <= upper_bound)

            d1 = Z3DistinguishingSolver._z3_discount_expr(x, s1.rule_kind, s1.params)
            d2 = Z3DistinguishingSolver._z3_discount_expr(x, s2.rule_kind, s2.params)
            solver.add(d1 != d2)

            if solver.check() == sat:
                model = solver.model()
                val_ref = model[x]
                val = float(val_ref.as_fraction()) if val_ref is not None else 50.0
                return CandidateExperiment(
                    target_endpoint_or_control=endpoint,
                    method="POST",
                    inputs={input_var: round(val, 2)},
                    semantic_relevance=0.95,
                    estimated_cost=1.0,
                    estimated_time_sec=0.2,
                    generated_by="z3_distinguisher",
                )

        # 2. Two-sided / disjoint inventory / quantity cap separation over integer domain
        if s1.rule_kind == "inventory_cap" and s2.rule_kind == "inventory_cap":
            q = Int("qty")
            solver = Solver()
            hi_limit = max(
                int(s1.params.get("max_stock", 10)),
                int(s2.params.get("max_stock", 10)),
                25,
            )
            solver.add(q >= 0, q <= hi_limit)

            def _z3_cap(params: dict[str, Any]) -> Any:
                from z3 import Or

                if "intervals" in params and isinstance(params["intervals"], list):
                    terms = []
                    for iv in params["intervals"]:
                        if len(iv) >= 4:
                            lo_v, hi_v = int(iv[0]), int(iv[1])
                            lo_c = (q >= lo_v) if iv[2] else (q > lo_v)
                            hi_c = (q <= hi_v) if iv[3] else (q < hi_v)
                            terms.append(And(lo_c, hi_c))
                    return Or(*terms) if terms else (q < 0)
                lo_v = int(params.get("min_stock", 1))
                hi_v = int(params.get("max_stock", 10))
                inc_lo = bool(params.get("inclusive_min", True))
                inc_hi = bool(params.get("inclusive", True))
                lo_c = (q >= lo_v) if inc_lo else (q > lo_v)
                hi_c = (q <= hi_v) if inc_hi else (q < hi_v)
                return And(lo_c, hi_c)

            solver.add(_z3_cap(s1.params) != _z3_cap(s2.params))
            if solver.check() == sat:
                val = int(solver.model()[q].as_long())
                return CandidateExperiment(
                    target_endpoint_or_control=endpoint,
                    method="POST",
                    inputs={"qty": val},
                    semantic_relevance=0.95,
                    estimated_cost=1.0,
                    estimated_time_sec=0.2,
                    generated_by="z3_distinguisher",
                )

        # 3. State guard separation
        if s1.rule_kind == "state_guard" and s2.rule_kind == "state_guard":
            a1 = {str(s) for s in s1.params.get("allowed_from", [])}
            a2 = {str(s) for s in s2.params.get("allowed_from", [])}
            sym_diff = sorted(a1 ^ a2)
            if sym_diff:
                return CandidateExperiment(
                    target_endpoint_or_control=endpoint,
                    method="POST",
                    inputs={"current_state": sym_diff[0]},
                    semantic_relevance=0.9,
                    estimated_cost=1.0,
                    estimated_time_sec=0.2,
                    generated_by="z3_distinguisher",
                )

        return None

    @staticmethod
    def _z3_discount_expr(x: Any, rule_kind: str, params: dict[str, Any]) -> Any:
        from z3 import If

        if rule_kind == "percentage_discount":
            rate = float(params.get("rate", 0.0))
            return x * rate

        if rule_kind == "threshold_discount":
            min_spend = float(params.get("min_spend", 0.0))
            disc_amt = float(params.get("discount_amount", 0.0))
            rate = float(params.get("rate", 0.0))
            reward = disc_amt if disc_amt > 0 else x * rate
            return If(x >= min_spend, reward, 0.0)

        if rule_kind == "tiered_discount":
            tiers = sorted(params.get("tiers", []), key=lambda t: float(t["min_spend"]))
            expr: Any = 0.0
            for t in tiers:
                expr = If(x >= float(t["min_spend"]), x * float(t["rate"]), expr)
            return expr

        return 0.0
