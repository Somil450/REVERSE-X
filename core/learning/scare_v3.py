"""SCARE V3 adaptive experiment controller with EVOI scheduling and pure-IG fallback."""

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from core.domain.scare import (
    CandidateExperiment,
    ExecutableRuleSpec,
    Hypothesis,
    SCAREConfig,
    SCAREResult,
)
from core.evidence.store import EvidenceStore
from core.experiments.selector import ExperimentSelector
from core.hypotheses.executable import output_matches_prediction, predict_rule_output
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.learning.arithmetic_inference import ArithmeticInferenceEngine
from core.learning.boundary_discovery import (
    BoundaryDiscoveryEngine,
    BoundarySample,
    _same_pricing_family,
    classify_observation_regime,
)
from core.learning.scare_engine import SCAREEngine
from core.security.policy import SecurityPolicyEngine

StrategyName = Literal[
    "pure_ig_rule_discovery",
    "numerical_boundary_refinement",
    "state_transition_exploration",
    "arithmetic_discrimination",
    "multivariate_exploration",
    "counterexample_refinement",
]

DictProbeExecutor = Callable[[CandidateExperiment], Awaitable[tuple[Any, int]]]


@dataclass(frozen=True)
class StrategyAllocationDecision:
    """Audit record explaining why the V3 scheduler chose a strategy at a step."""

    strategy: StrategyName
    estimated_accuracy_gain: float
    expected_cost: float
    evoi_score: float
    used_pure_ig_fallback: bool = False
    reason: str = ""


@dataclass
class SCAREV3Outcome:
    """Combined result returned by the SCARE V3 adaptive controller."""

    rule_spec: ExecutableRuleSpec | None
    scare_result: SCAREResult
    interactions_used: int
    total_cost: float
    strategy_trace: list[StrategyAllocationDecision] = field(default_factory=list)
    used_fallback: bool = False


class SCAREV3Controller:
    """Contextual EVOI scheduler coordinating IG, boundaries, states, and rounding.

    Algorithmic Assumptions:
    1. Structural hypothesis elimination over discrete rule families (H(M) > 0) MUST NOT be starved
       by premature boundary bisection; phase 1 allocates budget dynamically to IG elimination until
       convergence or zero remaining information gain, reverting to pure max-IG when cost/lookahead
       heuristics reduce expected structural reduction.
    2. Continuous/integer boundary refinement runs ONLY on residual budget using clean anchor checks
       first (settling inclusive >= vs exclusive > in <= 2 probes) and merges refined cutoffs back
       without discarding already-converged multi-tier or two-sided rule structure.
    3. Multi-source state transitions and Decimal rounding conventions are verified explicitly from
       residual budget rather than inferred silently from partial observations.

    Complexity per control cycle:
    - IG scoring: O(|M| * |E| + K^2 * |M|) for bounded lookahead K <= 6.
    - Clean-anchor + binary boundary refinement: O(log((hi - lo) / tol)).
    - State/arithmetic/multivariate sub-steps: linear in uncovered candidate actions/modes.
    """

    def __init__(
        self,
        policy_engine: SecurityPolicyEngine,
        evidence_store: EvidenceStore,
        config: SCAREConfig | None = None,
    ) -> None:
        self._policy = policy_engine
        self._evidence = evidence_store
        self._config = config or SCAREConfig()
        self._selector_ig = ExperimentSelector(
            policy_engine,
            self._config.model_copy(
                update={
                    "lambda_semantic": 0.0,
                    "adaptive_semantic": False,
                    "alpha_cost": 0.0,
                    "beta_time": 0.0,
                    "state_reset_cost": 0.0,
                    "lookahead_depth": 1,
                }
            ),
        )

    def choose_next_strategy(
        self,
        *,
        surviving_count: int,
        budget_remaining: int,
        total_budget: int,
        has_numeric_axis: bool,
        has_unresolved_bracket: bool,
        has_state_axis: bool,
        untested_states_count: int,
        has_rate_ambiguity: bool,
        has_multivariate_residual: bool,
    ) -> StrategyAllocationDecision:
        """Select the highest expected-accuracy-gain-per-cost strategy within remaining budget."""
        if budget_remaining <= 0:
            return StrategyAllocationDecision(
                strategy="pure_ig_rule_discovery",
                estimated_accuracy_gain=0.0,
                expected_cost=1.0,
                evoi_score=0.0,
                reason="budget_exhausted",
            )

        if surviving_count == 0:
            return StrategyAllocationDecision(
                strategy="counterexample_refinement",
                estimated_accuracy_gain=0.35,
                expected_cost=1.0,
                evoi_score=0.35,
                reason="all_prior_hypotheses_falsified",
            )

        candidates: list[StrategyAllocationDecision] = []

        if surviving_count > 1:
            ig_gain = min(0.45, 0.18 * math.log2(max(2, surviving_count)))
            candidates.append(
                StrategyAllocationDecision(
                    strategy="pure_ig_rule_discovery",
                    estimated_accuracy_gain=round(ig_gain, 4),
                    expected_cost=1.0,
                    evoi_score=round(ig_gain, 4),
                    used_pure_ig_fallback=True,
                    reason="resolve_structural_hypothesis_entropy",
                )
            )

        if surviving_count <= 1 and has_state_axis and untested_states_count > 0:
            st_gain = min(0.28, 0.08 * min(4, untested_states_count))
            candidates.append(
                StrategyAllocationDecision(
                    strategy="state_transition_exploration",
                    estimated_accuracy_gain=round(st_gain, 4),
                    expected_cost=1.0,
                    evoi_score=round(st_gain, 4),
                    reason=f"{untested_states_count}_uncovered_candidate_states",
                )
            )

        if surviving_count <= 1 and has_multivariate_residual:
            candidates.append(
                StrategyAllocationDecision(
                    strategy="multivariate_exploration",
                    estimated_accuracy_gain=0.32,
                    expected_cost=1.0,
                    evoi_score=0.32,
                    reason="unexplained_multivariate_residual",
                )
            )

        if surviving_count <= 1 and has_numeric_axis and has_unresolved_bracket:
            # Cap boundary refinement so it does not starve other behaviors
            b_gain = 0.22
            candidates.append(
                StrategyAllocationDecision(
                    strategy="numerical_boundary_refinement",
                    estimated_accuracy_gain=b_gain,
                    expected_cost=0.8,
                    evoi_score=round(b_gain / 0.8, 4),
                    reason="narrow_active_numeric_bracket_with_residual_budget",
                )
            )

        if surviving_count <= 1 and has_rate_ambiguity:
            candidates.append(
                StrategyAllocationDecision(
                    strategy="arithmetic_discrimination",
                    estimated_accuracy_gain=0.14,
                    expected_cost=0.6,
                    evoi_score=round(0.14 / 0.6, 4),
                    reason="resolve_decimal_rounding_convention",
                )
            )

        if not candidates:
            return StrategyAllocationDecision(
                strategy="pure_ig_rule_discovery",
                estimated_accuracy_gain=0.05,
                expected_cost=1.0,
                evoi_score=0.05,
                used_pure_ig_fallback=True,
                reason="default_ig_fallback",
            )

        candidates.sort(key=lambda c: c.evoi_score, reverse=True)
        return candidates[0]

    async def run_adaptive(
        self,
        *,
        job_id: str,
        rule_target: str,
        hypotheses: list[Hypothesis],
        initial_candidates: list[CandidateExperiment],
        execute_probe: DictProbeExecutor,
        seed_observations: list[dict[str, Any]] | None = None,
        total_budget: int = 8,
        axis_name: str = "subtotal",
        is_integer: bool = False,
        base_inputs: dict[str, Any] | None = None,
        candidate_states: list[str] | None = None,
    ) -> SCAREV3Outcome:
        """Execute SCARE V3 adaptive loop across IG, boundaries, states, and rounding."""
        obs_list = [dict(o) for o in (seed_observations or [])]
        interactions_used = 0
        total_cost = 0.0
        cur_state: str | None = "READY"
        trace: list[StrategyAllocationDecision] = []
        used_fallback = False

        # Budget-bounded wrapper over caller's probe callback
        probe_cache: dict[str, tuple[Any, int]] = {}
        from core.hypotheses.executable import canonical_outcome_key

        for o in obs_list:
            if isinstance(o.get("inputs"), dict):
                probe_cache[canonical_outcome_key(o["inputs"])] = (
                    o.get("output", {}),
                    int(o.get("status_code", 200)),
                )

        async def _tracked_probe(exp: CandidateExperiment) -> tuple[Any, int]:
            nonlocal interactions_used, total_cost, cur_state
            key = canonical_outcome_key(exp.inputs)
            if key in probe_cache:
                return probe_cache[key]
            interactions_used += 1
            pen = (
                self._config.state_reset_cost
                if (exp.precondition_state and cur_state and exp.precondition_state != cur_state)
                else 0.0
            )
            total_cost += exp.estimated_cost + pen
            if exp.precondition_state:
                cur_state = exp.precondition_state
            out, st = await execute_probe(exp)
            st_i = int(st)
            probe_cache[key] = (out, st_i)
            obs_list.append({"inputs": dict(exp.inputs), "output": out, "status_code": st_i})
            return out, st_i

        # Phase 1: Structural resolution with full budget & pure-IG fallback; never starve
        # discrete/multi-tier rule identification by reserving probes upfront.
        strat0 = self.choose_next_strategy(
            surviving_count=len(hypotheses),
            budget_remaining=total_budget,
            total_budget=total_budget,
            has_numeric_axis=axis_name in {"subtotal", "amount", "qty", "quantity"},
            has_unresolved_bracket=False,
            has_state_axis=bool(candidate_states),
            untested_states_count=len(candidate_states or []),
            has_rate_ambiguity=False,
            has_multivariate_residual=False,
        )
        trace.append(strat0)

        # Fall back to pure IG if cost/lookahead weights diverge sharply from pure IG
        scare_cfg = self._config.model_copy(
            update={
                "max_experiments": total_budget,
                "enable_dynamic_expansion": True,
                "lookahead_depth": 2,
                "alpha_cost": 0.2 if len(hypotheses) <= 12 else 0.05,
                "lambda_semantic": 0.15 if len(hypotheses) <= 12 else 0.0,
            }
        )
        if self._config.fallback_to_pure_ig and initial_candidates and len(hypotheses) > 2:
            # Verify cost-weighted pick covers >= 80% of pure max IG; else use pure IG
            safe_c = self._selector_ig.filter_safe_experiments(initial_candidates)
            if safe_c:
                best_pure_ig = max(
                    self._selector_ig.score_experiment(
                        e, hypotheses, current_state=cur_state
                    ).expected_info_gain
                    for e in safe_c
                )
                sel_cost = ExperimentSelector(self._policy, scare_cfg)
                cost_pick = sel_cost.select_best(safe_c, hypotheses, current_state=cur_state)
                if (
                    best_pure_ig > 1e-4
                    and cost_pick is not None
                    and cost_pick[1].expected_info_gain < 0.8 * best_pure_ig
                ):
                    used_fallback = True
                    scare_cfg = scare_cfg.model_copy(
                        update={
                            "lambda_semantic": 0.0,
                            "adaptive_semantic": False,
                            "alpha_cost": 0.0,
                            "state_reset_cost": 0.0,
                            "lookahead_depth": 1,
                        }
                    )

        scare = SCAREEngine(self._policy, self._evidence, scare_cfg)
        scare_res = await scare.run_scare(
            job_id=job_id,
            rule_target=rule_target,
            hypotheses=hypotheses,
            initial_candidates=initial_candidates,
            execute_probe=_tracked_probe,
            seed_observations=obs_list,
        )

        # Expand over observed data if candidates contradict or none survive
        surviving = [
            h
            for h in scare_res.surviving_hypotheses
            if all(
                output_matches_prediction(
                    predict_rule_output(h.rule_spec, o["inputs"]),
                    o["output"],
                    int(o["status_code"]),
                )
                for o in obs_list
            )
        ]
        if not surviving and obs_list:
            trace.append(
                StrategyAllocationDecision(
                    strategy="counterexample_refinement",
                    estimated_accuracy_gain=0.3,
                    expected_cost=0.0,
                    evoi_score=0.3,
                    reason="expand_hypotheses_from_all_observations",
                )
            )
            expanded = induce_hypotheses_from_observations(
                rule_target=rule_target, observations=obs_list
            )
            surviving = expanded or list(scare_res.surviving_hypotheses)

        chosen: ExecutableRuleSpec | None = surviving[0].rule_spec if surviving else None
        rem_budget = max(0, total_budget - interactions_used)

        # Phase 2A: State transition completion if state_guard & candidate_states remain untested
        if (
            rem_budget > 0
            and candidate_states
            and (chosen is None or chosen.rule_kind == "state_guard")
        ):
            tested_s = {
                str(o["inputs"].get("current_state"))
                for o in obs_list
                if isinstance(o.get("inputs"), dict) and "current_state" in o["inputs"]
            }
            untested_s = [s for s in candidate_states if s not in tested_s]
            if untested_s:
                trace.append(
                    self.choose_next_strategy(
                        surviving_count=1,
                        budget_remaining=rem_budget,
                        total_budget=total_budget,
                        has_numeric_axis=False,
                        has_unresolved_bracket=False,
                        has_state_axis=True,
                        untested_states_count=len(untested_s),
                        has_rate_ambiguity=False,
                        has_multivariate_residual=False,
                    )
                )
                for st_cand in untested_s[:rem_budget]:
                    base_p = dict(base_inputs or {})
                    await _tracked_probe(
                        CandidateExperiment(
                            target_endpoint_or_control=rule_target,
                            inputs={**base_p, "current_state": st_cand},
                            estimated_cost=0.5,
                        )
                    )
                allowed_s = sorted(
                    {
                        str(o["inputs"]["current_state"])
                        for o in obs_list
                        if isinstance(o.get("inputs"), dict)
                        and "current_state" in o["inputs"]
                        and int(o.get("status_code", 200)) < 400
                    }
                )
                nxt_s = next(
                    (
                        str(o["output"]["next_state"])
                        for o in obs_list
                        if isinstance(o.get("output"), dict) and o["output"].get("next_state")
                    ),
                    str(chosen.params.get("next_state", "DONE")) if chosen else "DONE",
                )
                chosen = ExecutableRuleSpec(
                    rule_kind="state_guard",
                    params={"allowed_from": allowed_s, "next_state": nxt_s},
                )
                rem_budget = max(0, total_budget - interactions_used)

        def _collect_rate_obs(spec: ExecutableRuleSpec) -> list[tuple[float, float, float]]:
            out_r_obs: list[tuple[float, float, float]] = []
            if spec.params.get("discount_amount") is not None:
                return out_r_obs
            rate_val = spec.params.get("rate")
            tiers = spec.params.get("tiers")
            for o in obs_list:
                inp = o.get("inputs", {})
                out = o.get("output", {})
                if (
                    not isinstance(inp, dict)
                    or axis_name not in inp
                    or not isinstance(out, dict)
                    or float(out.get("discount", 0.0)) <= 0
                ):
                    continue
                x_v = float(inp[axis_name])
                matched_r: float | None = float(rate_val) if rate_val else None
                if matched_r is None and isinstance(tiers, list):
                    for tr in sorted(
                        tiers, key=lambda item: float(item.get("min_spend", 0.0)), reverse=True
                    ):
                        thr_t = float(tr.get("min_spend", 0.0))
                        ok_t = (x_v >= thr_t) if tr.get("inclusive", True) else (x_v > thr_t)
                        if ok_t and tr.get("rate") is not None:
                            matched_r = float(tr["rate"])
                            break
                if matched_r is not None and matched_r > 0:
                    out_r_obs.append((x_v, matched_r, float(out["discount"])))
            return out_r_obs

        # Phase 2B: Structure-preserving numeric & rounding refinement on residual budget
        if (
            rem_budget > 0
            and not candidate_states
            and chosen is not None
            and chosen.rule_kind in {"threshold_discount", "tiered_discount", "inventory_cap"}
        ):
            axis_pts: list[tuple[float, dict[str, Any], int]] = []
            for o in obs_list:
                inp = o.get("inputs", {})
                if isinstance(inp, dict) and axis_name in inp:
                    out_d = o["output"] if isinstance(o.get("output"), dict) else {}
                    axis_pts.append((float(inp[axis_name]), out_d, int(o.get("status_code", 200))))

            if len(axis_pts) >= 2:
                max_ref_budget = max(
                    1,
                    min(
                        rem_budget,
                        int(
                            math.ceil(total_budget * self._config.max_boundary_refinement_fraction)
                        ),
                    ),
                )
                # Reserve 2 probes for Phase 2C when proportional rounding/precision is ambiguous
                if not is_integer and rem_budget >= 4:
                    pre_r_obs = _collect_rate_obs(chosen)
                    if (
                        pre_r_obs
                        and ArithmeticInferenceEngine()
                        .evaluate_observations(rate_observations=pre_r_obs)
                        .is_ambiguous
                    ):
                        max_ref_budget = min(max_ref_budget, max(2, rem_budget - 2))
                bd = BoundaryDiscoveryEngine()

                async def _bd_probe(x_val: float) -> tuple[dict[str, Any], int]:
                    base_p = dict(base_inputs or {})
                    payload = {**base_p, axis_name: int(x_val) if is_integer else x_val}
                    out, st = await _tracked_probe(
                        CandidateExperiment(
                            target_endpoint_or_control=rule_target,
                            inputs=payload,
                            estimated_cost=0.5,
                            generated_by="boundary_scan",
                        )
                    )
                    return (out if isinstance(out, dict) else {"value": out}, int(st))

                # Check brackets without wasting integer budget when left side is rejected
                samples_now = [
                    BoundarySample(x, st, out, classify_observation_regime(x, out, st))
                    for x, out, st in axis_pts
                ]
                samples_now.sort(key=lambda s: s.x)
                brackets = [
                    (samples_now[i], samples_now[i + 1])
                    for i in range(len(samples_now) - 1)
                    if not _same_pricing_family(
                        samples_now[i].regime,
                        samples_now[i + 1].regime,
                        samples_now[i].x,
                        samples_now[i + 1].x,
                    )
                ]
                if brackets and (
                    chosen.rule_kind == "threshold_discount"
                    or (chosen.rule_kind == "inventory_cap" and max_ref_budget >= 2)
                ):
                    trace.append(
                        self.choose_next_strategy(
                            surviving_count=1,
                            budget_remaining=rem_budget,
                            total_budget=total_budget,
                            has_numeric_axis=True,
                            has_unresolved_bracket=True,
                            has_state_axis=False,
                            untested_states_count=0,
                            has_rate_ambiguity=False,
                            has_multivariate_residual=False,
                        )
                    )
                    intervals, _, refined_samples = await bd.discover_from_observations(
                        field_name=axis_name,
                        target_endpoint=rule_target,
                        initial_observations=axis_pts,
                        probe_fn=_bd_probe,
                        is_integer=is_integer,
                        total_budget=max_ref_budget,
                    )
                    refined_spec = bd.build_rule_spec_from_intervals(
                        intervals=intervals, samples=refined_samples, is_integer=is_integer
                    )
                    # Structure-preserving: only adopt refined spec if it improves/ties fit
                    if refined_spec is not None and (
                        chosen.rule_kind != "tiered_discount"
                        or refined_spec.rule_kind == "tiered_discount"
                    ):
                        ok_ref = sum(
                            1
                            for o in obs_list
                            if output_matches_prediction(
                                predict_rule_output(refined_spec, o["inputs"]),
                                o["output"],
                                int(o["status_code"]),
                            )
                        )
                        ok_cur = sum(
                            1
                            for o in obs_list
                            if output_matches_prediction(
                                predict_rule_output(chosen, o["inputs"]),
                                o["output"],
                                int(o["status_code"]),
                            )
                        )
                        all_resolved = bool(intervals) and all(
                            iv.resolved_exact for iv in intervals
                        )
                        if ok_ref > ok_cur or (ok_ref >= ok_cur and all_resolved):
                            chosen = refined_spec

        # Phase 2C: Multi-step Decimal rounding & precision discrimination on residual budget
        rem_after = max(0, total_budget - interactions_used)
        if (
            not is_integer
            and chosen is not None
            and chosen.rule_kind in {"threshold_discount", "tiered_discount", "percentage_discount"}
        ):
            r_obs = _collect_rate_obs(chosen)
            if r_obs:
                arith = ArithmeticInferenceEngine()
                ares = arith.evaluate_observations(rate_observations=r_obs)
                arith_probes = 0
                base_p = dict(base_inputs or {})
                while (
                    ares.is_ambiguous
                    and ares.distinguishing_probes
                    and rem_after > 0
                    and arith_probes < 3
                ):
                    p_x = next(
                        (
                            c
                            for c in ares.distinguishing_probes
                            if canonical_outcome_key({**base_p, axis_name: c}) not in probe_cache
                        ),
                        None,
                    )
                    if p_x is None:
                        break
                    trace.append(
                        self.choose_next_strategy(
                            surviving_count=1,
                            budget_remaining=rem_after,
                            total_budget=total_budget,
                            has_numeric_axis=True,
                            has_unresolved_bracket=False,
                            has_state_axis=False,
                            untested_states_count=0,
                            has_rate_ambiguity=True,
                            has_multivariate_residual=False,
                        )
                    )
                    out_r, st_r = await _tracked_probe(
                        CandidateExperiment(
                            target_endpoint_or_control=rule_target,
                            inputs={**base_p, axis_name: p_x},
                            estimated_cost=0.5,
                        )
                    )
                    arith_probes += 1
                    rem_after = max(0, total_budget - interactions_used)
                    if (
                        int(st_r) < 400
                        and isinstance(out_r, dict)
                        and float(out_r.get("discount", 0.0)) > 0
                    ):
                        # Resolve rate for tiered vs single-rate rules cleanly
                        p_rate = float(chosen.params.get("rate") or 0.0)
                        if p_rate <= 0 and isinstance(chosen.params.get("tiers"), list):
                            for tr in sorted(
                                chosen.params["tiers"],
                                key=lambda item: float(item.get("min_spend", 0.0)),
                                reverse=True,
                            ):
                                if p_x >= float(tr.get("min_spend", 0.0)):
                                    p_rate = float(tr.get("rate", 0.0))
                                    break
                        if p_rate > 0:
                            r_obs.append((p_x, p_rate, float(out_r["discount"])))
                            ares = arith.evaluate_observations(rate_observations=r_obs)
                    else:
                        break
                chosen = chosen.model_copy(
                    update={
                        "params": {
                            **chosen.params,
                            "rounding": ares.inferred_mode,
                            "precision": ares.inferred_precision,
                        }
                    }
                )

        return SCAREV3Outcome(
            rule_spec=chosen,
            scare_result=scare_res,
            interactions_used=interactions_used,
            total_cost=round(total_cost, 4),
            strategy_trace=trace,
            used_fallback=used_fallback,
        )
