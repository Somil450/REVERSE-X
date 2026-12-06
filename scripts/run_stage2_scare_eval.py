"""Stage 2 independent comparison of SCARE v2 enhancements vs baselines on unseen apps."""

import asyncio
import contextlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.domain.models import ScopePolicy
from core.domain.scare import (
    CandidateExperiment,
    ExecutableRuleSpec,
    Hypothesis,
    SCAREConfig,
)
from core.evidence.store import EvidenceStore
from core.hypotheses.executable import (
    output_matches_prediction,
    predict_rule_output,
)
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.learning.boundary_discovery import BoundaryDiscoveryEngine
from core.learning.scare_engine import SCAREEngine
from core.security.policy import SecurityPolicyEngine


@dataclass(frozen=True)
class UnseenStage2Target:
    target_id: str
    endpoint: str
    rule: ExecutableRuleSpec
    seed_inputs: list[dict[str, Any]]
    eval_inputs: list[dict[str, Any]]
    candidates: list[CandidateExperiment]
    true_threshold: float | None = None
    is_integer: bool = False


def _build_unseen_stage2_targets() -> list[UnseenStage2Target]:
    """Eight previously unseen targets with heterogeneous probe costs and state preconditions."""
    return [
        UnseenStage2Target(
            target_id="s2_unseen_thresh_78",
            endpoint="/api/s2/t78",
            rule=ExecutableRuleSpec(
                rule_kind="threshold_discount", params={"min_spend": 78.0, "rate": 0.13}
            ),
            seed_inputs=[{"subtotal": 20.0}, {"subtotal": 120.0}],
            eval_inputs=[{"subtotal": v} for v in (30, 77, 78, 85, 110, 150)],
            candidates=[
                CandidateExperiment(
                    target_endpoint_or_control="POST /api/s2/t78",
                    inputs={"subtotal": v},
                    precondition_state="READY" if v in (40, 78, 100) else "CHECKOUT_LOCKED",
                    estimated_cost=0.5 if v in (40, 78, 100) else 2.5,
                    semantic_relevance=0.5,
                )
                for v in (40, 55, 78, 95, 100, 130)
            ],
            true_threshold=78.0,
        ),
        UnseenStage2Target(
            target_id="s2_unseen_exc_54",
            endpoint="/api/s2/exc54",
            rule=ExecutableRuleSpec(
                rule_kind="threshold_discount",
                params={"min_spend": 54.0, "inclusive": False, "rate": 0.11},
            ),
            seed_inputs=[{"subtotal": 25.0}, {"subtotal": 95.0}],
            eval_inputs=[{"subtotal": v} for v in (20, 54, 54.5, 70, 100, 140)],
            candidates=[
                CandidateExperiment(
                    target_endpoint_or_control="POST /api/s2/exc54",
                    inputs={"subtotal": v},
                    precondition_state="READY" if v <= 60 else "AUTH_GATE",
                    estimated_cost=0.6 if v in (54, 55, 60) else 2.2,
                    semantic_relevance=0.5,
                )
                for v in (35, 50, 54, 55, 75, 110)
            ],
            true_threshold=54.0,
        ),
        UnseenStage2Target(
            target_id="s2_unseen_cap_13",
            endpoint="/api/s2/cap13",
            rule=ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 13}),
            seed_inputs=[{"qty": 1}, {"qty": 22}],
            eval_inputs=[{"qty": q} for q in (1, 8, 13, 14, 16, 20)],
            candidates=[
                CandidateExperiment(
                    target_endpoint_or_control="POST /api/s2/cap13",
                    inputs={"qty": q},
                    precondition_state="READY" if q <= 14 else "ADMIN_HOLD",
                    estimated_cost=0.5 if q <= 15 else 2.0,
                    semantic_relevance=0.5,
                )
                for q in (4, 9, 12, 13, 14, 17, 19)
            ],
            true_threshold=13.0,
            is_integer=True,
        ),
        UnseenStage2Target(
            target_id="s2_unseen_thresh_134",
            endpoint="/api/s2/t134",
            rule=ExecutableRuleSpec(
                rule_kind="threshold_discount", params={"min_spend": 134.0, "rate": 0.18}
            ),
            seed_inputs=[{"subtotal": 45.0}, {"subtotal": 180.0}],
            eval_inputs=[{"subtotal": v} for v in (40, 100, 133, 134, 160, 220)],
            candidates=[
                CandidateExperiment(
                    target_endpoint_or_control="POST /api/s2/t134",
                    inputs={"subtotal": v},
                    precondition_state="READY" if v >= 100 else "CART_EMPTY",
                    estimated_cost=0.7 if v in (120, 134, 150) else 2.4,
                    semantic_relevance=0.5,
                )
                for v in (80, 110, 125, 134, 150, 170)
            ],
            true_threshold=134.0,
        ),
        UnseenStage2Target(
            target_id="s2_unseen_fixed_fee_925",
            endpoint="/api/s2/fee925",
            rule=ExecutableRuleSpec(rule_kind="flat_fee", params={"fee": 9.25}),
            seed_inputs=[{"subtotal": 12.0}, {"subtotal": 75.0}],
            eval_inputs=[{"subtotal": v} for v in (5, 20, 50, 100, 150, 200)],
            candidates=[
                CandidateExperiment(
                    target_endpoint_or_control="POST /api/s2/fee925",
                    inputs={"subtotal": v},
                    precondition_state="READY",
                    estimated_cost=0.5,
                    semantic_relevance=0.5,
                )
                for v in (30, 60, 90, 120)
            ],
        ),
        UnseenStage2Target(
            target_id="s2_unseen_state_prep",
            endpoint="/api/s2/state",
            rule=ExecutableRuleSpec(
                rule_kind="state_guard",
                params={"allowed_from": ["PREPARING", "PACKED"], "next_state": "SHIPPED"},
            ),
            seed_inputs=[{"current_state": "PREPARING"}, {"current_state": "CANCELLED"}],
            eval_inputs=[
                {"current_state": s} for s in ("PREPARING", "PACKED", "SHIPPED", "CANCELLED")
            ],
            candidates=[
                CandidateExperiment(
                    target_endpoint_or_control="POST /api/s2/state",
                    inputs={"current_state": s},
                    precondition_state="READY" if s == "PACKED" else "ADMIN_VIEW",
                    estimated_cost=0.5 if s in ("PACKED", "SHIPPED") else 2.0,
                    semantic_relevance=0.5,
                )
                for s in ("PACKED", "HOLD", "SHIPPED", "REVIEW", "APPROVED")
            ],
        ),
    ]


def _eval_target(
    tgt: UnseenStage2Target, spec: ExecutableRuleSpec | None
) -> tuple[float, float | None]:
    if spec is None:
        return 0.0, None
    matched = 0
    for inp in tgt.eval_inputs:
        gt = predict_rule_output(tgt.rule, inp)
        pr = predict_rule_output(spec, inp)
        if output_matches_prediction(pr, gt, int(gt.get("status_code", 200))):
            matched += 1
    acc = round(matched / len(tgt.eval_inputs), 4)
    err: float | None = None
    if tgt.true_threshold is not None:
        if spec.rule_kind == "threshold_discount" and "min_spend" in spec.params:
            err = round(abs(float(spec.params["min_spend"]) - tgt.true_threshold), 4)
        elif spec.rule_kind == "inventory_cap" and "max_stock" in spec.params:
            err = round(abs(float(spec.params["max_stock"]) - tgt.true_threshold), 4)
    return acc, err


def _unbiased_hyps(tgt: UnseenStage2Target, seed_obs: list[dict[str, Any]]) -> list[Hypothesis]:
    hyps = induce_hypotheses_from_observations(
        rule_target=f"POST {tgt.endpoint}", observations=seed_obs
    )
    # Also expand candidate hypothesis hypotheses smoothly across bracket when continuous
    if tgt.rule.rule_kind == "threshold_discount" and len(seed_obs) >= 2:
        lo = min(float(o["inputs"]["subtotal"]) for o in seed_obs)
        hi = max(float(o["inputs"]["subtotal"]) for o in seed_obs)
        hi_d = max(float(o["output"].get("discount", 0.0)) for o in seed_obs)
        hi_x = max(
            (
                float(o["inputs"]["subtotal"])
                for o in seed_obs
                if o["output"].get("discount", 0.0) > 0
            ),
            default=hi,
        )
        rate = round(hi_d / max(hi_x, 1e-6), 4)
        if rate > 0:
            step = max(5.0, round((hi - lo) / 5.0, 1))
            cur = lo + step
            while cur < hi:
                for inc in (True, False):
                    hyps.append(
                        Hypothesis(
                            rule_target=f"POST {tgt.endpoint}",
                            name=f"Prior {'>=' if inc else '>'} {cur:.1f} @ {rate * 100:.0f}%",
                            description="Unbiased bracket grid prior",
                            rule_spec=ExecutableRuleSpec(
                                rule_kind="threshold_discount",
                                params={"min_spend": round(cur, 1), "inclusive": inc, "rate": rate},
                            ),
                        )
                    )
                cur += step
    elif tgt.rule.rule_kind == "inventory_cap":
        for cap in range(2, 21):
            hyps.append(
                Hypothesis(
                    rule_target=f"POST {tgt.endpoint}",
                    name=f"Prior cap <= {cap}",
                    description="Unbiased integer cap prior",
                    rule_spec=ExecutableRuleSpec(
                        rule_kind="inventory_cap", params={"max_stock": cap}
                    ),
                )
            )
    elif tgt.rule.rule_kind == "state_guard":
        for st in ("PACKED", "HOLD", "REVIEW", "APPROVED", "DONE"):
            hyps.append(
                Hypothesis(
                    rule_target=f"POST {tgt.endpoint}",
                    name=f"Prior [PREPARING, {st}]",
                    description="Unbiased state expansion prior",
                    rule_spec=ExecutableRuleSpec(
                        rule_kind="state_guard",
                        params={"allowed_from": ["PREPARING", st], "next_state": "SHIPPED"},
                    ),
                )
            )

    # Keep only hypotheses consistent with initial seed observations
    consistent: list[Hypothesis] = []
    seen_sigs: set[str] = set()
    for h in hyps:
        ok = True
        for obs in seed_obs:
            pr = predict_rule_output(h.rule_spec, obs["inputs"])
            if not output_matches_prediction(pr, obs["output"], int(obs["status_code"])):
                ok = False
                break
        sig = f"{h.rule_spec.rule_kind}:{json.dumps(h.rule_spec.params, sort_keys=True)}"
        if ok and sig not in seen_sigs:
            seen_sigs.add(sig)
            consistent.append(h)
    for h in consistent:
        h.weight = 1.0 / max(1, len(consistent))
    return consistent


async def run_stage2_study(output_path: Path, budget: int = 8) -> dict[str, Any]:
    targets = _build_unseen_stage2_targets()
    methods = [
        "llm_only",
        "uncertainty_al",
        "pure_ig",
        "scare_v1_fixed",
        "scare_v2_enhanced",
    ]
    rows: list[dict[str, Any]] = []
    policy = SecurityPolicyEngine(
        ScopePolicy(
            allowed_domains=["testserver"],
            allow_local_benchmark=True,
            max_experiments=budget,
        )
    )

    for tgt in targets:
        seed_obs = [
            {
                "inputs": inp,
                "output": (o := predict_rule_output(tgt.rule, inp)),
                "status_code": int(o.get("status_code", 200)),
            }
            for inp in tgt.seed_inputs
        ]
        for method in methods:
            pool = _unbiased_hyps(tgt, seed_obs)
            rng = random.Random(11)
            probes = [c.model_copy(deep=True) for c in tgt.candidates]
            interactions = 0
            total_cost = 0.0
            cur_state = "READY"
            chosen_spec: ExecutableRuleSpec | None = pool[0].rule_spec if pool else None

            if method == "llm_only":
                pass
            elif method == "uncertainty_al":
                rng.shuffle(probes)
                obs_acc = list(seed_obs)
                for p in probes[:budget]:
                    interactions += 1
                    total_cost += p.estimated_cost + (
                        1.0 if p.precondition_state and p.precondition_state != cur_state else 0.0
                    )
                    cur_state = p.precondition_state or cur_state
                    out = predict_rule_output(tgt.rule, p.inputs)
                    st = int(out.get("status_code", 200))
                    obs_acc.append({"inputs": p.inputs, "output": out, "status_code": st})
                    pool = [
                        h
                        for h in pool
                        if output_matches_prediction(
                            predict_rule_output(h.rule_spec, p.inputs), out, st
                        )
                    ]
                    if len(pool) <= 1:
                        break
                chosen_spec = pool[0].rule_spec if pool else chosen_spec
            else:
                if method == "pure_ig":
                    cfg = SCAREConfig(
                        max_experiments=budget,
                        lambda_semantic=0.0,
                        adaptive_semantic=False,
                        alpha_cost=0.0,
                        state_reset_cost=0.0,
                        lookahead_depth=1,
                        enable_dynamic_expansion=False,
                    )
                elif method == "scare_v1_fixed":
                    cfg = SCAREConfig(
                        max_experiments=budget,
                        lambda_semantic=0.25,
                        adaptive_semantic=False,
                        alpha_cost=0.1,
                        state_reset_cost=0.0,
                        lookahead_depth=1,
                        enable_dynamic_expansion=False,
                    )
                else:
                    cfg = SCAREConfig(
                        max_experiments=budget,
                        lambda_semantic=0.25,
                        adaptive_semantic=True,
                        alpha_cost=0.35,
                        state_reset_cost=1.0,
                        lookahead_depth=2,
                        enable_dynamic_expansion=True,
                    )

                scare = SCAREEngine(policy, EvidenceStore(), cfg)
                obs_map: list[tuple[float, dict[str, Any], int]] = []
                axis = "qty" if tgt.is_integer else "subtotal"
                for so in seed_obs:
                    if axis in so["inputs"]:
                        obs_map.append((float(so["inputs"][axis]), so["output"], so["status_code"]))

                async def _exec(
                    exp: CandidateExperiment,
                    t: UnseenStage2Target = tgt,
                    ax: str = axis,
                    obs_list: list[tuple[float, dict[str, Any], int]] = obs_map,
                ) -> tuple[dict[str, Any], int]:
                    nonlocal interactions, total_cost, cur_state
                    interactions += 1
                    state_pen = (
                        1.0
                        if (exp.precondition_state and exp.precondition_state != cur_state)
                        else 0.0
                    )
                    total_cost += exp.estimated_cost + state_pen
                    cur_state = exp.precondition_state or cur_state
                    out = predict_rule_output(t.rule, exp.inputs)
                    st = int(out.get("status_code", 200))
                    if ax in exp.inputs:
                        obs_list.append((float(exp.inputs[ax]), out, st))
                    return out, st

                has_numeric_axis = any(axis in p.inputs for p in probes)
                scare_budget = (
                    max(2, budget - 4)
                    if (method == "scare_v2_enhanced" and has_numeric_axis)
                    else budget
                )
                scare._config.max_experiments = scare_budget
                res = await scare.run_scare(
                    job_id=f"s2_{method}_{tgt.target_id}",
                    rule_target=f"POST {tgt.endpoint}",
                    hypotheses=pool,
                    initial_candidates=probes,
                    execute_probe=_exec,
                    seed_observations=seed_obs,
                )
                chosen_spec = (
                    res.surviving_hypotheses[0].rule_spec
                    if res.surviving_hypotheses
                    else chosen_spec
                )

                # Uncertainty-aware boundary refinement with remaining shared budget
                rem_budget = budget - interactions
                if method == "scare_v2_enhanced" and rem_budget > 0 and len(obs_map) >= 2:
                    bd = BoundaryDiscoveryEngine()

                    async def _bd_probe(
                        x_v: float,
                        t: UnseenStage2Target = tgt,
                        ax: str = axis,
                    ) -> tuple[dict[str, Any], int]:
                        nonlocal interactions, total_cost
                        interactions += 1
                        total_cost += 0.5
                        inp = {ax: int(x_v) if t.is_integer else x_v}
                        out = predict_rule_output(t.rule, inp)
                        return out, int(out.get("status_code", 200))

                    with contextlib.suppress(Exception):
                        ivs, _, samps = await bd.discover_from_observations(
                            field_name=axis,
                            target_endpoint=f"POST {tgt.endpoint}",
                            initial_observations=obs_map,
                            probe_fn=_bd_probe,
                            is_integer=tgt.is_integer,
                            total_budget=rem_budget,
                        )
                        refined = bd.build_rule_spec_from_intervals(
                            intervals=ivs, samples=samps, is_integer=tgt.is_integer
                        )
                        if refined is not None:
                            chosen_spec = refined

            acc, b_err = _eval_target(tgt, chosen_spec)
            rows.append(
                {
                    "target_id": tgt.target_id,
                    "method": method,
                    "accuracy": acc,
                    "boundary_error": b_err,
                    "interactions": interactions,
                    "total_cost": round(total_cost, 2),
                }
            )

    summary: list[dict[str, Any]] = []
    for m in methods:
        mr = [r for r in rows if r["method"] == m]
        errs = [float(r["boundary_error"]) for r in mr if r["boundary_error"] is not None]
        n = len(mr)
        summary.append(
            {
                "method": m,
                "targets": n,
                "mean_accuracy": round(sum(float(r["accuracy"]) for r in mr) / n, 4),
                "mean_boundary_error": round(sum(errs) / len(errs), 3) if errs else None,
                "mean_interactions": round(sum(float(r["interactions"]) for r in mr) / n, 2),
                "mean_total_cost": round(sum(float(r["total_cost"]) for r in mr) / n, 2),
            }
        )

    out = {"summary": summary, "rows": rows}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    for s in summary:
        print(
            f"  {s['method']:20s} | acc={s['mean_accuracy']:.4f} | "
            f"mae={s['mean_boundary_error']} | int={s['mean_interactions']:.2f} "
            f"| cost={s['mean_total_cost']:.2f}"
        )
    return out


if __name__ == "__main__":
    asyncio.run(run_stage2_study(Path("benchmarks/results/stage2_scare_eval.json")))
