"""Unit and baseline-comparison tests for Stage 6 SCARE active learning."""

import random

from adapters.llm.providers import MockLLMProvider
from core.domain.behavior import BehavioralIR
from core.domain.models import ScopePolicy
from core.domain.scare import (
    CandidateExperiment,
    ExecutableRuleSpec,
    Hypothesis,
    SCAREConfig,
    StoppingReason,
)
from core.evidence.store import EvidenceStore
from core.experiments.selector import ExperimentSelector
from core.hypotheses.executable import predict_rule_output
from core.hypotheses.generator import (
    HypothesisGenerator,
    ProposedHypothesisBatch,
    ProposedHypothesisItem,
)
from core.learning.constraint_solver import Z3DistinguishingSolver
from core.learning.scare_engine import SCAREEngine
from core.security.policy import SecurityPolicyEngine


def test_z3_distinguishing_solver_separates_thresholds() -> None:
    h1 = Hypothesis(
        rule_target="/api/discount",
        name="10% >= 50",
        description="10% off at 50+",
        rule_spec=ExecutableRuleSpec(
            rule_kind="threshold_discount", params={"min_spend": 50.0, "rate": 0.10}
        ),
    )
    h2 = Hypothesis(
        rule_target="/api/discount",
        name="$15 >= 100",
        description="$15 off at 100+",
        rule_spec=ExecutableRuleSpec(
            rule_kind="threshold_discount",
            params={"min_spend": 100.0, "discount_amount": 15.0},
        ),
    )
    exp = Z3DistinguishingSolver.find_distinguishing_experiment(h1, h2, endpoint="/api/discount")
    assert exp is not None
    p1 = predict_rule_output(h1.rule_spec, exp.inputs)
    p2 = predict_rule_output(h2.rule_spec, exp.inputs)
    assert p1 != p2


def test_selector_enforces_safety_before_ig_scoring() -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(
            allowed_domains=["127.0.0.1"],
            allowed_methods=["GET", "POST"],
            allow_local_benchmark=True,
        )
    )
    selector = ExperimentSelector(policy)
    unsafe = CandidateExperiment(
        target_endpoint_or_control="https://external.evil/steal",
        method="DELETE",
        inputs={"subtotal": 75},
    )
    safe = CandidateExperiment(
        target_endpoint_or_control="http://127.0.0.1:9000/api/discount",
        method="POST",
        inputs={"subtotal": 75},
    )
    filtered = selector.filter_safe_experiments([unsafe, safe])
    assert len(filtered) == 1
    assert filtered[0].experiment_id == safe.experiment_id


async def test_scare_converges_and_beats_random_baseline_on_discount_rules() -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True)
    )
    store = EvidenceStore()

    # Hidden ground truth: Tiered discount (50->5%, 100->15%)
    ground_truth = ExecutableRuleSpec(
        rule_kind="tiered_discount",
        params={
            "tiers": [
                {"min_spend": 50.0, "rate": 0.05},
                {"min_spend": 100.0, "rate": 0.15},
            ]
        },
    )

    async def probe(exp: CandidateExperiment) -> tuple[dict[str, object], int]:
        return predict_rule_output(ground_truth, exp.inputs), 200

    # LLM proposes competing domain hypotheses including flat, threshold, and tiered candidates
    def llm_handler(schema: type, _prompt: str) -> ProposedHypothesisBatch:
        return ProposedHypothesisBatch(
            hypotheses=[
                ProposedHypothesisItem(
                    name="Flat 20% off",
                    description="Always 20% off",
                    rule_kind="percentage_discount",
                    params={"rate": 0.20},
                ),
                ProposedHypothesisItem(
                    name="Threshold >= 50 -> 10%",
                    description="10% discount when subtotal >= 50",
                    rule_kind="threshold_discount",
                    params={"min_spend": 50.0, "rate": 0.10},
                ),
                ProposedHypothesisItem(
                    name="Tiered (50->5%, 100->15%)",
                    description="Two-tier volume discount",
                    rule_kind="tiered_discount",
                    params={
                        "tiers": [
                            {"min_spend": 50.0, "rate": 0.05},
                            {"min_spend": 100.0, "rate": 0.15},
                        ]
                    },
                ),
            ]
        )

    gen = HypothesisGenerator(MockLLMProvider(structured_handler=llm_handler))
    hypotheses = await gen.generate_for_domain(
        rule_target="/api/discount",
        domain_hint="shopping cart discount pricing",
        observations=[
            {"inputs": {"subtotal": 40}, "output": {"discount": 0.0}},
            {"inputs": {"subtotal": 60}, "output": {"discount": 3.0}},
        ],
    )
    assert len(hypotheses) >= 4  # Induced observation models + LLM semantic candidates

    # Candidate pool includes uninformative inputs (subtotal=0, 10, 20) plus informative ones
    candidates = [
        CandidateExperiment(
            target_endpoint_or_control="/api/discount",
            method="POST",
            inputs={"subtotal": amt},
        )
        for amt in [5, 10, 15, 20, 25, 30, 35, 60, 120]
    ]

    ir = BehavioralIR(
        project_id="proj_1",
        job_id="job_1",
        target_url="http://127.0.0.1:9000",
    )
    scare = SCAREEngine(policy, store, SCAREConfig(max_experiments=10))
    res = await scare.run_scare(
        job_id="job_1",
        rule_target="/api/discount",
        hypotheses=hypotheses,
        initial_candidates=candidates,
        execute_probe=probe,
        behavioral_ir=ir,
    )

    assert res.stopping_reason == StoppingReason.HYPOTHESES_CONVERGED
    assert len(res.surviving_hypotheses) == 1
    assert res.surviving_hypotheses[0].rule_spec.rule_kind == "tiered_discount"
    assert res.final_entropy < res.initial_entropy
    assert len(ir.rules) == 1
    assert ir.rules[0].evidence_refs

    # Compare against random exploration baseline across 20 seeds
    rng = random.Random(42)
    random_steps: list[int] = []
    for _ in range(20):
        pool = [h.model_copy(deep=True) for h in hypotheses]
        shuffled = list(candidates)
        rng.shuffle(shuffled)
        steps = 0
        for c in shuffled:
            steps += 1
            obs = predict_rule_output(ground_truth, c.inputs)
            pool = [h for h in pool if predict_rule_output(h.rule_spec, c.inputs) == obs]
            if len(pool) <= 1:
                break
        random_steps.append(steps)

    avg_random = sum(random_steps) / len(random_steps)
    assert res.interactions_used <= avg_random


async def test_scare_detects_indistinguishable_hypotheses_honestly() -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True)
    )
    store = EvidenceStore()
    h1 = Hypothesis(
        rule_target="/api/fee",
        name="Fee A",
        description="Fee 5",
        rule_spec=ExecutableRuleSpec(rule_kind="flat_fee", params={"fee": 5.0}),
    )
    h2 = Hypothesis(
        rule_target="/api/fee",
        name="Fee B",
        description="Also Fee 5",
        rule_spec=ExecutableRuleSpec(rule_kind="flat_fee", params={"fee": 5.0}),
    )
    h1.weight = 0.5
    h2.weight = 0.5

    async def probe(exp: CandidateExperiment) -> tuple[dict[str, object], int]:
        return {"fee": 5.0, "total": 25.0}, 200

    ir = BehavioralIR(project_id="p", job_id="j", target_url="http://127.0.0.1:9000")
    scare = SCAREEngine(policy, store, SCAREConfig(max_experiments=5))
    res = await scare.run_scare(
        job_id="j",
        rule_target="/api/fee",
        hypotheses=[h1, h2],
        initial_candidates=[
            CandidateExperiment(
                target_endpoint_or_control="/api/fee", method="POST", inputs={"subtotal": 20}
            )
        ],
        execute_probe=probe,
        behavioral_ir=ir,
    )
    assert res.stopping_reason == StoppingReason.INDISTINGUISHABLE_HYPOTHESES
    assert res.is_ambiguous
    assert len(ir.unknowns) == 1
