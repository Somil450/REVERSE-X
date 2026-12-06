"""Stage C unit tests for adaptive semantic weighting and open-ended observation induction."""

from core.domain.models import ScopePolicy
from core.domain.scare import (
    CandidateExperiment,
    ExecutableRuleSpec,
    Hypothesis,
    SCAREConfig,
)
from core.evidence.store import EvidenceStore
from core.experiments.selector import ExperimentSelector
from core.hypotheses.executable import predict_rule_output
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.learning.scare_engine import SCAREEngine
from core.security.policy import SecurityPolicyEngine


def test_adaptive_semantic_weighting_prevents_zero_ig_and_late_bias() -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True)
    )
    h1 = Hypothesis(
        rule_target="POST /api/calc",
        name="H1",
        description="10%",
        rule_spec=ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.10}),
        weight=0.5,
    )
    h2 = Hypothesis(
        rule_target="POST /api/calc",
        name="H2",
        description="20%",
        rule_spec=ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.20}),
        weight=0.5,
    )
    # Zero-IG probe with high semantic relevance must score 0.0 under adaptive weighting
    zero_ig_probe = CandidateExperiment(
        target_endpoint_or_control="/api/calc",
        method="POST",
        inputs={"subtotal": 0.0},
        semantic_relevance=1.0,
        estimated_cost=0.0,
        estimated_time_sec=0.0,
    )
    # Informative probe with lower static semantic relevance
    split_probe = CandidateExperiment(
        target_endpoint_or_control="/api/calc",
        method="POST",
        inputs={"subtotal": 50.0},
        semantic_relevance=0.2,
        estimated_cost=0.0,
        estimated_time_sec=0.0,
    )

    adaptive_sel = ExperimentSelector(
        policy, SCAREConfig(lambda_semantic=0.5, adaptive_semantic=True)
    )
    score_zero = adaptive_sel.score_experiment(zero_ig_probe, [h1, h2])
    score_split = adaptive_sel.score_experiment(split_probe, [h1, h2])
    assert score_zero.expected_info_gain == 0.0
    assert score_zero.total_score == 0.0
    assert score_split.total_score > score_zero.total_score


def test_open_ended_induction_handles_arbitrary_unseen_parameters() -> None:
    # Arbitrary unseen 12.5% discount when subtotal >= 80 (never in hardcoded templates)
    observations = [
        {
            "inputs": {"subtotal": 40},
            "output": {"discount": 0.0, "total": 40.0},
            "status_code": 200,
        },
        {
            "inputs": {"subtotal": 120},
            "output": {"discount": 15.0, "total": 105.0},
            "status_code": 200,
        },
    ]
    induced = induce_hypotheses_from_observations(
        rule_target="POST /api/custom",
        observations=observations,
    )
    assert len(induced) >= 2
    assert any(
        predict_rule_output(h.rule_spec, {"subtotal": 120})["discount"] == 15.0 for h in induced
    )

    # Arbitrary unseen capacity cap of 13
    cap_obs = [
        {"inputs": {"qty": 10}, "output": {"accepted": True}, "status_code": 200},
        {"inputs": {"qty": 16}, "output": {"accepted": False}, "status_code": 409},
    ]
    cap_hyps = induce_hypotheses_from_observations(
        rule_target="POST /api/reserve",
        observations=cap_obs,
    )
    assert any(h.rule_spec.params.get("max_stock") == 13 for h in cap_hyps)


async def test_lookahead_state_cost_and_dynamic_expansion() -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True, max_experiments=6)
    )
    store = EvidenceStore()
    selector = ExperimentSelector(
        policy,
        SCAREConfig(
            adaptive_semantic=True,
            lookahead_depth=2,
            alpha_cost=0.5,
            state_reset_cost=2.0,
        ),
    )

    h1 = Hypothesis(
        rule_target="/api/t",
        name="thresh >= 50 10%",
        description="10%",
        rule_spec=ExecutableRuleSpec(
            rule_kind="threshold_discount", params={"min_spend": 50.0, "rate": 0.10}
        ),
    )
    h2 = Hypothesis(
        rule_target="/api/t",
        name="thresh >= 80 10%",
        description="10%",
        rule_spec=ExecutableRuleSpec(
            rule_kind="threshold_discount", params={"min_spend": 80.0, "rate": 0.10}
        ),
    )
    h3 = Hypothesis(
        rule_target="/api/t",
        name="thresh >= 110 10%",
        description="10%",
        rule_spec=ExecutableRuleSpec(
            rule_kind="threshold_discount", params={"min_spend": 110.0, "rate": 0.10}
        ),
    )
    for h in (h1, h2, h3):
        h.weight = 1.0 / 3.0

    # Equally informative probes: one stays in current_state='CART' and is cheap; the other resets
    in_state = CandidateExperiment(
        target_endpoint_or_control="/api/t",
        inputs={"subtotal": 60.0},
        precondition_state="CART",
        estimated_cost=0.5,
    )
    cross_state = CandidateExperiment(
        target_endpoint_or_control="/api/t",
        inputs={"subtotal": 95.0},
        precondition_state="ADMIN",
        estimated_cost=2.5,
    )
    best = selector.select_best([cross_state, in_state], [h1, h2, h3], current_state="CART")
    assert best is not None
    assert best[0].experiment_id == in_state.experiment_id

    # Dynamic expansion recovers from completely falsified initial prior pool
    scare = SCAREEngine(
        policy, store, SCAREConfig(max_experiments=4, enable_dynamic_expansion=True)
    )
    gt = ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.13})
    wrong_h1 = Hypothesis(
        rule_target="/api/t",
        name="Wrong 10%",
        description="Wrong",
        rule_spec=ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.10}),
        weight=0.5,
    )
    wrong_h2 = Hypothesis(
        rule_target="/api/t",
        name="Wrong 20%",
        description="Wrong",
        rule_spec=ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": 0.20}),
        weight=0.5,
    )

    async def _probe(exp: CandidateExperiment) -> tuple[dict[str, float | bool], int]:
        return predict_rule_output(gt, exp.inputs), 200

    res = await scare.run_scare(
        job_id="dyn_exp",
        rule_target="/api/t",
        hypotheses=[wrong_h1, wrong_h2],
        initial_candidates=[
            CandidateExperiment(target_endpoint_or_control="/api/t", inputs={"subtotal": 50.0}),
            CandidateExperiment(target_endpoint_or_control="/api/t", inputs={"subtotal": 100.0}),
        ],
        execute_probe=_probe,
    )
    assert res.surviving_hypotheses
    assert res.surviving_hypotheses[0].rule_spec.params.get("rate") == 0.13
