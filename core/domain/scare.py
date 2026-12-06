"""Domain models for SCARE (Semantic-Causal Active Reconstruction Engine)."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.domain.models import new_id, utc_now


class HypothesisStatus(StrEnum):
    """Lifecycle status of a competing executable hypothesis."""

    ACTIVE = "active"
    FALSIFIED = "falsified"
    SURVIVING = "surviving"


class StoppingReason(StrEnum):
    """Principled stopping conditions for the SCARE learning loop."""

    BUDGET_EXHAUSTED = "budget_exhausted"
    ACTION_SPACE_EXHAUSTED = "action_space_exhausted"
    HYPOTHESES_CONVERGED = "hypotheses_converged"
    INDISTINGUISHABLE_HYPOTHESES = "indistinguishable_hypotheses"
    VALIDATION_THRESHOLD_MET = "validation_threshold_met"
    REQUIRES_HUMAN_AUTHORIZATION = "requires_human_authorization"


class ExecutableRuleSpec(BaseModel):
    """Safe, declarative executable representation of a candidate business rule."""

    rule_kind: Literal[
        "percentage_discount",
        "threshold_discount",
        "tiered_discount",
        "flat_fee",
        "inventory_cap",
        "state_guard",
        "constraint_guard",
        "multivariate_rule",
        "expression",
    ]
    params: dict[str, Any] = Field(default_factory=dict)
    expression: str = ""


class Hypothesis(BaseModel):
    """A competing executable explanation of observed target behavior."""

    hypothesis_id: str = Field(default_factory=lambda: new_id("hyp"))
    rule_target: str
    name: str
    description: str
    rule_spec: ExecutableRuleSpec
    status: HypothesisStatus = HypothesisStatus.ACTIVE
    weight: float = Field(default=1.0, ge=0.0)
    source: Literal["deterministic_template", "llm_semantic", "z3_refined"] = (
        "deterministic_template"
    )
    contradictions: int = 0
    confirmations: int = 0
    evidence_refs: list[str] = Field(default_factory=list)


class CandidateExperiment(BaseModel):
    """A permitted probe experiment in the target application."""

    experiment_id: str = Field(default_factory=lambda: new_id("exp"))
    target_endpoint_or_control: str
    method: str = "POST"
    inputs: dict[str, Any] = Field(default_factory=dict)
    semantic_relevance: float = Field(default=0.5, ge=0.0, le=1.0)
    estimated_cost: float = Field(default=1.0, ge=0.0)
    estimated_time_sec: float = Field(default=0.2, ge=0.0)
    is_safe: bool = True
    precondition_state: str | None = None
    result_state: str | None = None
    generated_by: Literal["template", "z3_distinguisher", "boundary_scan"] = "template"


class ExperimentScore(BaseModel):
    """Information-theoretic and cost-aware score for a candidate experiment."""

    experiment_id: str
    expected_info_gain: float
    semantic_relevance: float
    cost: float
    time_sec: float
    total_score: float
    prior_entropy: float
    expected_posterior_entropy: float


class ExperimentOutcome(BaseModel):
    """Observed result from executing an experiment against the target system."""

    outcome_id: str = Field(default_factory=lambda: new_id("out"))
    experiment: CandidateExperiment
    observed_output: Any
    normalized_key: str
    status_code: int = 200
    evidence_id: str = ""
    falsified_hypothesis_ids: list[str] = Field(default_factory=list)
    surviving_hypothesis_ids: list[str] = Field(default_factory=list)
    entropy_before: float = 0.0
    entropy_after: float = 0.0
    recorded_at: datetime = Field(default_factory=utc_now)


class SCAREConfig(BaseModel):
    """Hyperparameters and budget limits for SCARE active learning."""

    max_experiments: int = Field(default=25, ge=1, le=500)
    lambda_semantic: float = Field(default=0.25, ge=0.0)
    adaptive_semantic: bool = True
    alpha_cost: float = Field(default=0.1, ge=0.0)
    beta_time: float = Field(default=0.1, ge=0.0)
    state_reset_cost: float = Field(default=0.5, ge=0.0)
    lookahead_depth: int = Field(default=1, ge=1, le=2)
    enable_dynamic_expansion: bool = True
    stochastic_noise_epsilon: float = Field(default=0.05, ge=0.0, le=0.4)
    min_info_gain_threshold: float = Field(default=1e-4, ge=0.0)
    max_contradictions_before_prune: int = Field(default=1, ge=1)
    target_validation_accuracy: float = Field(default=0.95, gt=0.0, le=1.0)
    enable_v3_controller: bool = True
    fallback_to_pure_ig: bool = True
    max_boundary_refinement_fraction: float = Field(default=0.5, gt=0.0, le=1.0)


class SCAREResult(BaseModel):
    """Complete output of a SCARE learning run."""

    rule_target: str
    surviving_hypotheses: list[Hypothesis] = Field(default_factory=list)
    falsified_hypotheses: list[Hypothesis] = Field(default_factory=list)
    experiment_history: list[ExperimentOutcome] = Field(default_factory=list)
    stopping_reason: StoppingReason
    initial_entropy: float = 0.0
    final_entropy: float = 0.0
    interactions_used: int = 0
    is_ambiguous: bool = False
