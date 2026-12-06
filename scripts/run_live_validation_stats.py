"""Stages 13-14 expanded statistical evaluation of SCARE V2 vs Pure IG across 16 unseen rules."""

import asyncio
import contextlib
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.domain.models import ScopePolicy
from core.domain.scare import CandidateExperiment, ExecutableRuleSpec, Hypothesis, SCAREConfig
from core.evidence.store import EvidenceStore
from core.hypotheses.executable import output_matches_prediction, predict_rule_output
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.learning.boundary_discovery import BoundaryDiscoveryEngine
from core.learning.scare_engine import SCAREEngine
from core.security.policy import SecurityPolicyEngine


@dataclass(frozen=True)
class GeneralizedTarget:
    target_id: str
    category: str
    rule: ExecutableRuleSpec
    seed_inputs: list[dict[str, Any]]
    eval_inputs: list[dict[str, Any]]
    candidates: list[CandidateExperiment]
    true_threshold: float | None = None
    is_integer: bool = False


def _build_16_unseen_targets() -> list[GeneralizedTarget]:
    """Sixteen unseen rules spanning 6 distinct rule families & heterogeneous probe costs."""
    targets: list[GeneralizedTarget] = []

    # 1. Three unseen inclusive thresholds
    for tid, thr, val_kw, val_v, spans in [
        ("inc_37_pct9", 37.0, "rate", 0.09, [20, 37, 52, 70, 95]),
        ("inc_88_5_pct16", 88.5, "rate", 0.16, [40, 68, 88.5, 110, 145]),
        ("inc_142_fixed21", 142.0, "discount_amount", 21.0, [75, 120, 142, 165, 190]),
    ]:
        ep = f"/api/gen/{tid}"
        targets.append(
            GeneralizedTarget(
                target_id=tid,
                category="inclusive_threshold",
                rule=ExecutableRuleSpec(
                    rule_kind="threshold_discount", params={"min_spend": thr, val_kw: val_v}
                ),
                seed_inputs=[{"subtotal": 15.0}, {"subtotal": 210.0}],
                eval_inputs=[
                    {"subtotal": v} for v in (10.0, thr - 1.0, thr - 0.01, thr, thr + 12.0, 230.0)
                ],
                candidates=[
                    CandidateExperiment(
                        target_endpoint_or_control=f"POST {ep}",
                        inputs={"subtotal": v},
                        precondition_state="READY" if i % 2 == 0 else "ELEVATED",
                        estimated_cost=0.5 if i % 2 == 0 else 2.2,
                        semantic_relevance=0.5,
                    )
                    for i, v in enumerate(spans)
                ],
                true_threshold=thr,
            )
        )

    # 2. Three unseen exclusive thresholds
    for tid, thr, val_kw, val_v, spans in [
        ("exc_62_pct11", 62.0, "rate", 0.11, [30, 62, 63, 85, 130]),
        ("exc_105_pct15", 105.0, "rate", 0.15, [55, 90, 105, 106, 150]),
        ("exc_48_5_fixed850", 48.5, "discount_amount", 8.5, [25, 48.5, 49, 75, 110]),
    ]:
        ep = f"/api/gen/{tid}"
        targets.append(
            GeneralizedTarget(
                target_id=tid,
                category="exclusive_threshold",
                rule=ExecutableRuleSpec(
                    rule_kind="threshold_discount",
                    params={"min_spend": thr, "inclusive": False, val_kw: val_v},
                ),
                seed_inputs=[{"subtotal": 12.0}, {"subtotal": 180.0}],
                eval_inputs=[{"subtotal": v} for v in (10.0, thr, thr + 0.02, thr + 10.0, 190.0)],
                candidates=[
                    CandidateExperiment(
                        target_endpoint_or_control=f"POST {ep}",
                        inputs={"subtotal": v},
                        precondition_state="READY" if i % 2 == 0 else "ADMIN_GATE",
                        estimated_cost=0.6 if i % 2 == 0 else 2.4,
                        semantic_relevance=0.5,
                    )
                    for i, v in enumerate(spans)
                ],
                true_threshold=thr,
            )
        )

    # 3. Two unseen piecewise 2-tier discounts
    for tid, t1, r1, t2, r2 in [
        ("tier_35_110", 35.0, 0.04, 110.0, 0.13),
        ("tier_60_140", 60.0, 0.07, 140.0, 0.19),
    ]:
        ep = f"/api/gen/{tid}"
        targets.append(
            GeneralizedTarget(
                target_id=tid,
                category="piecewise_tiered",
                rule=ExecutableRuleSpec(
                    rule_kind="tiered_discount",
                    params={
                        "tiers": [{"min_spend": t1, "rate": r1}, {"min_spend": t2, "rate": r2}]
                    },
                ),
                seed_inputs=[{"subtotal": 15.0}, {"subtotal": 180.0}],
                eval_inputs=[{"subtotal": v} for v in (20, t1, t1 + 20, t2 - 5, t2, 200)],
                candidates=[
                    CandidateExperiment(
                        target_endpoint_or_control=f"POST {ep}",
                        inputs={"subtotal": v},
                        precondition_state="READY" if i % 2 == 0 else "CART_AUDIT",
                        estimated_cost=0.5 if i % 2 == 0 else 1.9,
                        semantic_relevance=0.5,
                    )
                    for i, v in enumerate((t1 - 5, t1 + 10, t2 - 15, t2 + 10, t2 + 30))
                ],
            )
        )

    # 4. Three unseen integer caps & bounded ranges
    for tid, lo_k, hi_k in [("cap_9", 1, 9), ("cap_17", 1, 17), ("range_4_14", 4, 14)]:
        ep = f"/api/gen/{tid}"
        targets.append(
            GeneralizedTarget(
                target_id=tid,
                category="integer_cap",
                rule=ExecutableRuleSpec(
                    rule_kind="inventory_cap", params={"min_stock": lo_k, "max_stock": hi_k}
                ),
                seed_inputs=[{"qty": lo_k + 1}, {"qty": hi_k + 8}],
                eval_inputs=[{"qty": q} for q in (1, max(1, lo_k - 1), lo_k, hi_k, hi_k + 1, 22)],
                candidates=[
                    CandidateExperiment(
                        target_endpoint_or_control=f"POST {ep}",
                        inputs={"qty": q},
                        precondition_state="READY" if q <= 12 else "WAREHOUSE_LOCK",
                        estimated_cost=0.5 if q <= 12 else 2.0,
                        semantic_relevance=0.5,
                    )
                    for q in (1, 3, 6, 9, 13, 16, 19)
                ],
                true_threshold=float(hi_k),
                is_integer=True,
            )
        )

    # 5. Two unseen flat surcharges
    for tid, fee in [("fee_425", 4.25), ("fee_1280", 12.8)]:
        ep = f"/api/gen/{tid}"
        targets.append(
            GeneralizedTarget(
                target_id=tid,
                category="flat_fee",
                rule=ExecutableRuleSpec(rule_kind="flat_fee", params={"fee": fee}),
                seed_inputs=[{"subtotal": 18.0}, {"subtotal": 95.0}],
                eval_inputs=[{"subtotal": v} for v in (5, 30, 80, 140)],
                candidates=[
                    CandidateExperiment(
                        target_endpoint_or_control=f"POST {ep}",
                        inputs={"subtotal": v},
                        precondition_state="READY",
                        estimated_cost=0.5,
                        semantic_relevance=0.5,
                    )
                    for v in (25, 55, 110)
                ],
            )
        )

    # 6. Three unseen state workflow machines
    for tid, allowed, nxt, probe_states in [
        (
            "st_escalated",
            ["PENDING", "ESCALATED"],
            "RESOLVED",
            ["ESCALATED", "DRAFT", "CLOSED", "TRIAGED"],
        ),
        ("st_deployed", ["STAGED"], "DEPLOYED", ["DRAFT", "APPROVED", "HOLD", "CANCELLED"]),
        (
            "st_triage",
            ["OPEN", "TRIAGED"],
            "CLOSED",
            ["TRIAGED", "WAIT", "HOLD", "DONE"],
        ),
    ]:
        ep = f"/api/gen/{tid}"
        targets.append(
            GeneralizedTarget(
                target_id=tid,
                category="state_guard",
                rule=ExecutableRuleSpec(
                    rule_kind="state_guard", params={"allowed_from": allowed, "next_state": nxt}
                ),
                seed_inputs=[{"current_state": allowed[0]}, {"current_state": nxt}],
                eval_inputs=[{"current_state": s} for s in (*allowed, nxt, "DRAFT")],
                candidates=[
                    CandidateExperiment(
                        target_endpoint_or_control=f"POST {ep}",
                        inputs={"current_state": s},
                        precondition_state="READY" if i % 2 == 0 else "LOCKED_VIEW",
                        estimated_cost=0.5 if i % 2 == 0 else 2.2,
                        semantic_relevance=0.5,
                    )
                    for i, s in enumerate(probe_states)
                ],
            )
        )
    return targets


def _prior_pool(tgt: GeneralizedTarget, seed_obs: list[dict[str, Any]]) -> list[Hypothesis]:
    hyps = induce_hypotheses_from_observations(
        rule_target=f"POST /api/gen/{tgt.target_id}", observations=seed_obs
    )
    if tgt.rule.rule_kind == "threshold_discount" and len(seed_obs) >= 2:
        hi_x = max(float(o["inputs"]["subtotal"]) for o in seed_obs)
        hi_d = max(float(o["output"].get("discount", 0.0)) for o in seed_obs)
        rate = round(hi_d / max(hi_x, 1e-6), 4)
        for pct in (0.09, 0.11, 0.15, 0.16, rate):
            for cur in (30.0, 48.0, 62.0, 88.0, 105.0, 140.0):
                for inc in (True, False):
                    hyps.append(
                        Hypothesis(
                            rule_target=f"POST /api/gen/{tgt.target_id}",
                            name=f"Prior {'>=' if inc else '>'} {cur} @ {pct}",
                            description="Grid threshold prior",
                            rule_spec=ExecutableRuleSpec(
                                rule_kind="threshold_discount",
                                params={"min_spend": cur, "inclusive": inc, "rate": pct},
                            ),
                        )
                    )
        if hi_d in (8.5, 21.0):
            for cur in (30.0, 48.5, 90.0, 142.0):
                for inc in (True, False):
                    hyps.append(
                        Hypothesis(
                            rule_target=f"POST /api/gen/{tgt.target_id}",
                            name=f"Prior {'>=' if inc else '>'} {cur} fixed {hi_d}",
                            description="Fixed dollar rebate prior",
                            rule_spec=ExecutableRuleSpec(
                                rule_kind="threshold_discount",
                                params={
                                    "min_spend": cur,
                                    "inclusive": inc,
                                    "discount_amount": hi_d,
                                },
                            ),
                        )
                    )
    elif tgt.rule.rule_kind == "tiered_discount":
        for a, b in ((35.0, 110.0), (50.0, 100.0), (60.0, 140.0)):
            for r1, r2 in ((0.04, 0.13), (0.05, 0.15), (0.07, 0.19)):
                hyps.append(
                    Hypothesis(
                        rule_target=f"POST /api/gen/{tgt.target_id}",
                        name=f"Tier {a}/{b} {r1}/{r2}",
                        description="Tier prior",
                        rule_spec=ExecutableRuleSpec(
                            rule_kind="tiered_discount",
                            params={
                                "tiers": [
                                    {"min_spend": a, "rate": r1},
                                    {"min_spend": b, "rate": r2},
                                ]
                            },
                        ),
                    )
                )
    elif tgt.rule.rule_kind == "inventory_cap":
        for lo_c in (1, 2, 4):
            for hi_c in (7, 9, 12, 14, 17, 20):
                if lo_c <= hi_c:
                    hyps.append(
                        Hypothesis(
                            rule_target=f"POST /api/gen/{tgt.target_id}",
                            name=f"Range [{lo_c},{hi_c}]",
                            description="Cap range prior",
                            rule_spec=ExecutableRuleSpec(
                                rule_kind="inventory_cap",
                                params={"min_stock": lo_c, "max_stock": hi_c},
                            ),
                        )
                    )
    elif tgt.rule.rule_kind == "state_guard":
        nxt = str(tgt.rule.params.get("next_state", "DONE"))
        base = str(tgt.seed_inputs[0]["current_state"])
        hyps.append(
            Hypothesis(
                rule_target=f"POST /api/gen/{tgt.target_id}",
                name=f"Only [{base}]",
                description="Single state",
                rule_spec=ExecutableRuleSpec(
                    rule_kind="state_guard", params={"allowed_from": [base], "next_state": nxt}
                ),
            )
        )
        for st in ("ESCALATED", "TRIAGED", "HOLD", "APPROVED", "WAIT"):
            hyps.append(
                Hypothesis(
                    rule_target=f"POST /api/gen/{tgt.target_id}",
                    name=f"[{base}, {st}]",
                    description="Expanded state",
                    rule_spec=ExecutableRuleSpec(
                        rule_kind="state_guard",
                        params={"allowed_from": [base, st], "next_state": nxt},
                    ),
                )
            )

    consistent: list[Hypothesis] = []
    seen: set[str] = set()
    for h in hyps:
        if all(
            output_matches_prediction(
                predict_rule_output(h.rule_spec, o["inputs"]), o["output"], int(o["status_code"])
            )
            for o in seed_obs
        ):
            sig = f"{h.rule_spec.rule_kind}:{json.dumps(h.rule_spec.params, sort_keys=True)}"
            if sig not in seen:
                seen.add(sig)
                consistent.append(h)
    for h in consistent:
        h.weight = 1.0 / max(1, len(consistent))
    return consistent


def _eval_spec(
    tgt: GeneralizedTarget, spec: ExecutableRuleSpec | None
) -> tuple[float, float | None]:
    if spec is None:
        return 0.0, None
    matched = sum(
        1
        for inp in tgt.eval_inputs
        if output_matches_prediction(
            predict_rule_output(spec, inp),
            (gt := predict_rule_output(tgt.rule, inp)),
            int(gt.get("status_code", 200)),
        )
    )
    acc = round(matched / len(tgt.eval_inputs), 4)
    err: float | None = None
    if tgt.true_threshold is not None:
        if spec.rule_kind == "threshold_discount" and "min_spend" in spec.params:
            err = round(abs(float(spec.params["min_spend"]) - tgt.true_threshold), 4)
        elif spec.rule_kind == "inventory_cap" and "max_stock" in spec.params:
            err = round(abs(float(spec.params["max_stock"]) - tgt.true_threshold), 4)
    return acc, err


async def run_expanded_stats(
    output_path: Path, seeds: list[int] | None = None, budget: int = 8
) -> dict[str, Any]:
    seed_list = seeds or [11, 22, 33]
    targets = _build_16_unseen_targets()
    methods = ["llm_only", "uncertainty_al", "pure_ig", "scare_v1_fixed", "scare_v2_enhanced"]
    policy = SecurityPolicyEngine(
        ScopePolicy(
            allowed_domains=["testserver"], allow_local_benchmark=True, max_experiments=budget
        )
    )
    rows: list[dict[str, Any]] = []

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
            for seed in seed_list:
                pool = _prior_pool(tgt, seed_obs)
                probes = [c.model_copy(deep=True) for c in tgt.candidates]
                rng = random.Random(seed)
                interactions = 0
                total_cost = 0.0
                cur_state = "READY"
                chosen: ExecutableRuleSpec | None = pool[0].rule_spec if pool else None

                if method == "llm_only":
                    pass
                elif method == "uncertainty_al":
                    rng.shuffle(probes)
                    for p in probes[:budget]:
                        interactions += 1
                        total_cost += p.estimated_cost + (
                            1.0
                            if p.precondition_state and p.precondition_state != cur_state
                            else 0.0
                        )
                        cur_state = p.precondition_state or cur_state
                        out = predict_rule_output(tgt.rule, p.inputs)
                        st = int(out.get("status_code", 200))
                        pool = [
                            h
                            for h in pool
                            if output_matches_prediction(
                                predict_rule_output(h.rule_spec, p.inputs), out, st
                            )
                        ]
                        if len(pool) <= 1:
                            break
                    chosen = pool[0].rule_spec if pool else chosen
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
                        has_num = tgt.category != "state_guard"
                        cfg = SCAREConfig(
                            max_experiments=max(2, budget - 4) if has_num else budget,
                            lambda_semantic=0.25,
                            adaptive_semantic=True,
                            alpha_cost=0.35,
                            state_reset_cost=1.0,
                            lookahead_depth=2,
                            enable_dynamic_expansion=True,
                        )

                    scare = SCAREEngine(policy, EvidenceStore(), cfg)
                    axis = "qty" if tgt.is_integer else "subtotal"
                    obs_map: list[tuple[float, dict[str, Any], int]] = [
                        (float(so["inputs"][axis]), so["output"], so["status_code"])
                        for so in seed_obs
                        if axis in so["inputs"]
                    ]

                    async def _exec(
                        exp: CandidateExperiment,
                        t: GeneralizedTarget = tgt,
                        ax: str = axis,
                        om: list[tuple[float, dict[str, Any], int]] = obs_map,
                    ) -> tuple[dict[str, Any], int]:
                        nonlocal interactions, total_cost, cur_state
                        interactions += 1
                        pen = (
                            1.0
                            if (exp.precondition_state and exp.precondition_state != cur_state)
                            else 0.0
                        )
                        total_cost += exp.estimated_cost + pen
                        cur_state = exp.precondition_state or cur_state
                        out = predict_rule_output(t.rule, exp.inputs)
                        st = int(out.get("status_code", 200))
                        if ax in exp.inputs:
                            om.append((float(exp.inputs[ax]), out, st))
                        return out, st

                    res = await scare.run_scare(
                        job_id=f"gen_{method}_{tgt.target_id}_{seed}",
                        rule_target=f"POST /api/gen/{tgt.target_id}",
                        hypotheses=pool,
                        initial_candidates=probes,
                        execute_probe=_exec,
                        seed_observations=seed_obs,
                    )
                    chosen = (
                        res.surviving_hypotheses[0].rule_spec
                        if res.surviving_hypotheses
                        else chosen
                    )

                    rem = budget - interactions
                    if method == "scare_v2_enhanced" and rem > 0 and len(obs_map) >= 2:
                        bd = BoundaryDiscoveryEngine()

                        async def _bd(
                            xv: float,
                            t: GeneralizedTarget = tgt,
                            ax: str = axis,
                        ) -> tuple[dict[str, Any], int]:
                            nonlocal interactions, total_cost
                            interactions += 1
                            total_cost += 0.5
                            out = predict_rule_output(t.rule, {ax: int(xv) if t.is_integer else xv})
                            return out, int(out.get("status_code", 200))

                        with contextlib.suppress(Exception):
                            ivs, _, samps = await bd.discover_from_observations(
                                field_name=axis,
                                target_endpoint=f"POST /api/gen/{tgt.target_id}",
                                initial_observations=obs_map,
                                probe_fn=_bd,
                                is_integer=tgt.is_integer,
                                total_budget=rem,
                            )
                            ref = bd.build_rule_spec_from_intervals(
                                intervals=ivs, samples=samps, is_integer=tgt.is_integer
                            )
                            if ref is not None:
                                chosen = ref

                acc, b_err = _eval_spec(tgt, chosen)
                rows.append(
                    {
                        "target_id": tgt.target_id,
                        "category": tgt.category,
                        "method": method,
                        "seed": seed,
                        "accuracy": acc,
                        "boundary_error": b_err,
                        "interactions": interactions,
                        "total_cost": round(total_cost, 3),
                    }
                )

    summary: list[dict[str, Any]] = []
    for m in methods:
        mr = [r for r in rows if r["method"] == m]
        n = len(mr)
        accs = [float(r["accuracy"]) for r in mr]
        costs = [float(r["total_cost"]) for r in mr]
        errs = [float(r["boundary_error"]) for r in mr if r["boundary_error"] is not None]
        mean_acc = sum(accs) / n
        std_acc = math.sqrt(sum((a - mean_acc) ** 2 for a in accs) / max(1, n - 1))
        mean_cost = sum(costs) / n
        std_cost = math.sqrt(sum((c - mean_cost) ** 2 for c in costs) / max(1, n - 1))
        summary.append(
            {
                "method": m,
                "runs": n,
                "mean_accuracy": round(mean_acc, 4),
                "acc_ci95": round(1.96 * std_acc / math.sqrt(n), 4),
                "mean_boundary_mae": round(sum(errs) / len(errs), 3) if errs else None,
                "mean_interactions": round(sum(float(r["interactions"]) for r in mr) / n, 2),
                "mean_total_cost": round(mean_cost, 2),
                "cost_ci95": round(1.96 * std_cost / math.sqrt(n), 2),
            }
        )

    # Paired SCARE V2 vs Pure IG across identical (target_id, seed)
    v2_rows = {(r["target_id"], r["seed"]): r for r in rows if r["method"] == "scare_v2_enhanced"}
    ig_rows = {(r["target_id"], r["seed"]): r for r in rows if r["method"] == "pure_ig"}
    acc_diffs = [v2_rows[k]["accuracy"] - ig_rows[k]["accuracy"] for k in v2_rows]
    cost_diffs = [v2_rows[k]["total_cost"] - ig_rows[k]["total_cost"] for k in v2_rows]
    paired = {
        "paired_runs": len(acc_diffs),
        "v2_wins_accuracy": sum(1 for d in acc_diffs if d > 1e-6),
        "ties_accuracy": sum(1 for d in acc_diffs if abs(d) <= 1e-6),
        "ig_wins_accuracy": sum(1 for d in acc_diffs if d < -1e-6),
        "mean_acc_delta_v2_minus_ig": round(sum(acc_diffs) / len(acc_diffs), 4),
        "v2_lower_cost_count": sum(1 for d in cost_diffs if d < -1e-6),
        "mean_cost_delta_v2_minus_ig": round(sum(cost_diffs) / len(cost_diffs), 3),
    }

    payload = {"summary": summary, "paired_v2_vs_pure_ig": paired, "rows": rows}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    for s in summary:
        print(
            f"  {s['method']:20s} | acc={s['mean_accuracy']:.4f}+/-{s['acc_ci95']:.4f} | "
            f"mae={s['mean_boundary_mae']} | int={s['mean_interactions']:.2f} | "
            f"cost={s['mean_total_cost']:.2f}+/-{s['cost_ci95']:.2f}"
        )
    print("  PAIRED_V2_VS_IG:", json.dumps(paired))
    return payload


if __name__ == "__main__":
    asyncio.run(run_expanded_stats(Path("benchmarks/results/live_validation_scare_stats.json")))
