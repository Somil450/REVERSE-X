"""Stage C SCARE ablation benchmark: fixed vs adaptive semantic, pure IG, and open-ended."""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from benchmarks.apps.catalog import BenchmarkAppSpec, get_benchmark_catalog
from core.domain.models import ScopePolicy
from core.domain.scare import (
    CandidateExperiment,
    ExecutableRuleSpec,
    Hypothesis,
    SCAREConfig,
)
from core.evidence.store import EvidenceStore
from core.hypotheses.executable import canonical_outcome_key, predict_rule_output
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.learning.constraint_solver import Z3DistinguishingSolver
from core.learning.scare_engine import SCAREEngine
from core.security.policy import SecurityPolicyEngine


@dataclass(frozen=True)
class OpenEndedTarget:
    target_id: str
    endpoint: str
    rule: ExecutableRuleSpec
    seed_inputs: list[dict[str, Any]]
    eval_inputs: list[dict[str, Any]]
    candidate_inputs: list[dict[str, Any]]


def _unseen_open_ended_targets() -> list[OpenEndedTarget]:
    """Six unseen rules with parameters not present in any predefined hypothesis pool."""
    return [
        OpenEndedTarget(
            target_id="unseen_rate_17",
            endpoint="/api/unseen/rate17",
            rule=ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.17}),
            seed_inputs=[{"subtotal": 20.0}, {"subtotal": 100.0}],
            eval_inputs=[{"subtotal": v} for v in (10, 35, 50, 75, 110, 200)],
            candidate_inputs=[{"subtotal": v} for v in (15, 40, 65, 90, 130, 180)],
        ),
        OpenEndedTarget(
            target_id="unseen_thresh_73_amt",
            endpoint="/api/unseen/thresh73",
            rule=ExecutableRuleSpec(
                rule_kind="threshold_discount", params={"min_spend": 73.0, "discount_amount": 11.5}
            ),
            seed_inputs=[{"subtotal": 20.0}, {"subtotal": 40.0}],
            eval_inputs=[{"subtotal": v} for v in (10, 60, 73, 85, 120, 160)],
            candidate_inputs=[{"subtotal": v} for v in (50, 73, 80, 100, 125, 150)],
        ),
        OpenEndedTarget(
            target_id="unseen_tiered_3tier",
            endpoint="/api/unseen/tiered",
            rule=ExecutableRuleSpec(
                rule_kind="tiered_discount",
                params={
                    "tiers": [
                        {"min_spend": 40.0, "rate": 0.04},
                        {"min_spend": 90.0, "rate": 0.12},
                        {"min_spend": 160.0, "rate": 0.22},
                    ]
                },
            ),
            seed_inputs=[{"subtotal": 30.0}, {"subtotal": 60.0}],
            eval_inputs=[{"subtotal": v} for v in (20, 45, 95, 130, 165, 220)],
            candidate_inputs=[{"subtotal": v} for v in (40, 85, 90, 120, 160, 210)],
        ),
        OpenEndedTarget(
            target_id="unseen_flat_fee_675",
            endpoint="/api/unseen/fee",
            rule=ExecutableRuleSpec(rule_kind="flat_fee", params={"fee": 6.75}),
            seed_inputs=[{"subtotal": 10.0}, {"subtotal": 50.0}],
            eval_inputs=[{"subtotal": v} for v in (0, 15, 40, 75, 100, 180)],
            candidate_inputs=[{"subtotal": v} for v in (25, 60, 80, 120)],
        ),
        OpenEndedTarget(
            target_id="unseen_cap_14",
            endpoint="/api/unseen/cap14",
            rule=ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": 14}),
            seed_inputs=[{"qty": 2}, {"qty": 20}],
            eval_inputs=[{"qty": q} for q in (1, 5, 14, 15, 18, 25)],
            candidate_inputs=[{"qty": q} for q in (3, 7, 10, 13, 14, 15, 17)],
        ),
        OpenEndedTarget(
            target_id="unseen_state_hold",
            endpoint="/api/unseen/state",
            rule=ExecutableRuleSpec(
                rule_kind="state_guard",
                params={"allowed_from": ["DRAFT", "HOLD"], "next_state": "APPROVED"},
            ),
            seed_inputs=[{"current_state": "DRAFT"}, {"current_state": "REJECTED"}],
            eval_inputs=[{"current_state": s} for s in ("DRAFT", "HOLD", "REJECTED", "APPROVED")],
            candidate_inputs=[{"current_state": s} for s in ("HOLD", "APPROVED", "CANCELLED")],
        ),
    ]


def _eval_rule(spec: ExecutableRuleSpec, client: TestClient, spec_app: BenchmarkAppSpec) -> float:
    total = 0
    matched = 0
    for trace in spec_app.held_out_traces:
        for step in trace.steps:
            total += 1
            resp = client.post(step.path, json=step.payload)
            pred = predict_rule_output(spec, step.payload)
            pred_status = int(pred.get("status_code", 200))
            if resp.status_code != pred_status:
                continue
            if resp.status_code >= 400:
                matched += 1
                continue
            orig = resp.json()
            if all(orig.get(k) == v for k, v in pred.items() if k in orig):
                matched += 1
    return round(matched / total, 4) if total else 0.0


async def _run_closed_pool_ablation(
    *,
    name: str,
    lambda_semantic: float,
    adaptive_semantic: bool,
    adversarial_semantics: bool,
) -> dict[str, Any]:
    per_app: list[dict[str, Any]] = []
    catalog = get_benchmark_catalog()
    for app_spec in catalog:
        app = app_spec.create_app()
        policy = SecurityPolicyEngine(
            ScopePolicy(
                allowed_domains=["testserver"],
                allow_local_benchmark=True,
                max_experiments=8,
            )
        )
        hyps = app_spec.initial_hypotheses_factory()
        probes = [p.model_copy(deep=True) for p in app_spec.candidate_probes]
        if adversarial_semantics:
            # Assign high misleading semantic relevance to low/non-discriminating probes
            # and low semantic relevance to middle probes.
            for idx, p in enumerate(probes):
                p.semantic_relevance = 0.95 if idx in {0, len(probes) - 1} else 0.1

        with TestClient(app) as client:
            scare = SCAREEngine(
                policy,
                EvidenceStore(),
                SCAREConfig(
                    max_experiments=8,
                    lambda_semantic=lambda_semantic,
                    adaptive_semantic=adaptive_semantic,
                ),
            )

            async def _exec(
                exp: CandidateExperiment,
                ep: str = app_spec.endpoint_path,
                c: TestClient = client,
            ) -> tuple[dict[str, Any], int]:
                r = c.post(ep, json=exp.inputs)
                body = (
                    r.json()
                    if r.status_code < 400
                    else {"accepted": False, "status_code": r.status_code}
                )
                return body, r.status_code

            res = await scare.run_scare(
                job_id=f"ab_{name}_{app_spec.app_id}",
                rule_target=f"POST {app_spec.endpoint_path}",
                hypotheses=hyps,
                initial_candidates=probes,
                execute_probe=_exec,
            )
            winner = res.surviving_hypotheses[0] if res.surviving_hypotheses else None
            acc = _eval_rule(winner.rule_spec, client, app_spec) if winner else 0.0
            per_app.append(
                {
                    "app_id": app_spec.app_id,
                    "accuracy": acc,
                    "interactions": res.interactions_used,
                    "surviving": len(res.surviving_hypotheses),
                    "probe_sequence": [h.experiment.inputs for h in res.experiment_history],
                }
            )
    return {
        "variant": name,
        "adversarial_semantics": adversarial_semantics,
        "mean_accuracy": round(sum(r["accuracy"] for r in per_app) / len(per_app), 4),
        "mean_interactions": round(sum(r["interactions"] for r in per_app) / len(per_app), 2),
        "per_app": per_app,
    }


def _eval_open_ended(target: OpenEndedTarget, inferred: Hypothesis | None) -> float:
    if inferred is None:
        return 0.0
    matched = 0
    for inp in target.eval_inputs:
        gt = predict_rule_output(target.rule, inp)
        pr = predict_rule_output(inferred.rule_spec, inp)
        if canonical_outcome_key(gt) == canonical_outcome_key(pr):
            matched += 1
    return round(matched / len(target.eval_inputs), 4)


async def _run_open_ended_comparison() -> dict[str, Any]:
    targets = _unseen_open_ended_targets()
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["testserver"], allow_local_benchmark=True, max_experiments=6)
    )
    inducer_only_rows: list[dict[str, Any]] = []
    scare_open_rows: list[dict[str, Any]] = []

    for tgt in targets:
        # 1) Seed-only observation baseline (0 active probes, only 2 initial observations)
        seed_obs = [
            {
                "inputs": inp,
                "output": predict_rule_output(tgt.rule, inp),
                "status_code": int(predict_rule_output(tgt.rule, inp).get("status_code", 200)),
            }
            for inp in tgt.seed_inputs
        ]
        seed_hyps = induce_hypotheses_from_observations(
            rule_target=f"POST {tgt.endpoint}", observations=seed_obs
        )
        best_seed = seed_hyps[0] if seed_hyps else None
        inducer_only_rows.append(
            {
                "target_id": tgt.target_id,
                "accuracy": _eval_open_ended(tgt, best_seed),
                "interactions": 0,
                "chosen_rule": best_seed.rule_spec.model_dump() if best_seed else None,
            }
        )

        # 2) Iterative open-ended SCARE (induce + Z3 distinguishing probe + active refinement)
        obs = list(seed_obs)
        interactions = 0
        tried_keys = {canonical_outcome_key(inp) for inp in tgt.seed_inputs}
        chosen: Hypothesis | None = None
        for _ in range(6):
            hyps = induce_hypotheses_from_observations(
                rule_target=f"POST {tgt.endpoint}", observations=obs
            )
            if len(hyps) <= 1 and chosen is not None:
                chosen = hyps[0] if hyps else chosen
                break
            cands: list[CandidateExperiment] = [
                CandidateExperiment(
                    target_endpoint_or_control=f"POST {tgt.endpoint}",
                    method="POST",
                    inputs=ci,
                    semantic_relevance=0.5,
                )
                for ci in tgt.candidate_inputs
                if canonical_outcome_key(ci) not in tried_keys
            ]
            if len(hyps) >= 2:
                z3_probe = Z3DistinguishingSolver.find_distinguishing_experiment(
                    hyps[0], hyps[1], endpoint=f"POST {tgt.endpoint}"
                )
                if z3_probe and canonical_outcome_key(z3_probe.inputs) not in tried_keys:
                    cands.append(z3_probe)
            if not cands:
                chosen = hyps[0] if hyps else None
                break
            scare = SCAREEngine(
                policy,
                EvidenceStore(),
                SCAREConfig(max_experiments=1, lambda_semantic=0.25, adaptive_semantic=True),
            )

            async def _probe(
                exp: CandidateExperiment, t: OpenEndedTarget = tgt
            ) -> tuple[dict[str, Any], int]:
                out = predict_rule_output(t.rule, exp.inputs)
                return out, int(out.get("status_code", 200))

            step_res = await scare.run_scare(
                job_id=f"oe_{tgt.target_id}_{interactions}",
                rule_target=f"POST {tgt.endpoint}",
                hypotheses=hyps,
                initial_candidates=cands,
                execute_probe=_probe,
            )
            if step_res.interactions_used == 0:
                chosen = hyps[0] if hyps else None
                break
            last = step_res.experiment_history[-1]
            interactions += 1
            tried_keys.add(canonical_outcome_key(last.experiment.inputs))
            obs.append(
                {
                    "inputs": last.experiment.inputs,
                    "output": last.observed_output,
                    "status_code": int(last.observed_output.get("status_code", 200)),
                }
            )
            # Re-induce on expanded observations and prefer exact-matching rules
            re_hyps = induce_hypotheses_from_observations(
                rule_target=f"POST {tgt.endpoint}", observations=obs
            )
            chosen = (
                re_hyps[0]
                if re_hyps
                else (step_res.surviving_hypotheses[0] if step_res.surviving_hypotheses else None)
            )

        scare_open_rows.append(
            {
                "target_id": tgt.target_id,
                "accuracy": _eval_open_ended(tgt, chosen),
                "interactions": interactions,
                "chosen_rule": chosen.rule_spec.model_dump() if chosen else None,
            }
        )

    return {
        "seed_only_inducer": {
            "mean_accuracy": round(
                sum(r["accuracy"] for r in inducer_only_rows) / len(inducer_only_rows), 4
            ),
            "mean_interactions": 0.0,
            "per_target": inducer_only_rows,
        },
        "iterative_open_ended_scare": {
            "mean_accuracy": round(
                sum(r["accuracy"] for r in scare_open_rows) / len(scare_open_rows), 4
            ),
            "mean_interactions": round(
                sum(r["interactions"] for r in scare_open_rows) / len(scare_open_rows), 2
            ),
            "per_target": scare_open_rows,
        },
    }


async def main() -> None:
    closed_configs = [
        ("pure_ig", 0.0, False, False),
        ("fixed_lambda_025", 0.25, False, False),
        ("adaptive_semantic_025", 0.25, True, False),
        ("fixed_lambda_025_adv_semantic", 0.25, False, True),
        ("adaptive_semantic_025_adv_semantic", 0.25, True, True),
    ]
    closed_results = [
        await _run_closed_pool_ablation(
            name=n, lambda_semantic=lam, adaptive_semantic=adap, adversarial_semantics=adv
        )
        for n, lam, adap, adv in closed_configs
    ]
    open_ended = await _run_open_ended_comparison()

    payload = {"closed_pool_ablation": closed_results, "open_ended_induction": open_ended}
    out_path = Path("benchmarks/results/scare_ablation.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print("=== Closed Pool SCARE Ablation ===")
    for row in closed_results:
        print(
            f"  {row['variant']:36s} | acc={row['mean_accuracy']:.4f} "
            f"| interactions={row['mean_interactions']:.2f}"
        )
    print("=== Open-Ended Unseen Induction ===")
    for k, v in open_ended.items():
        print(
            f"  {k:28s} | acc={v['mean_accuracy']:.4f} | interactions={v['mean_interactions']:.2f}"
        )


if __name__ == "__main__":
    asyncio.run(main())
