"""Stage C unit tests for adaptive semantic weighting and open-ended observation induction."""

from core.domain.models import ScopePolicy
from core.domain.scare import (
    CandidateExperiment,
    ExecutableRuleSpec,
    Hypothesis,
    SCAREConfig,
)
from core.experiments.selector import ExperimentSelector
from core.hypotheses.executable import predict_rule_output
from core.hypotheses.inducer import induce_hypotheses_from_observations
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
