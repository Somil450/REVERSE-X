"""Behavioral Intermediate Representation (Behavioral IR) schemas."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from core.domain.models import EpistemicStatus, new_id


class IRField(BaseModel):
    """Typed data field on an entity, endpoint input, or output."""

    name: str
    field_type: Literal["string", "integer", "number", "boolean", "array", "object", "unknown"]
    required: bool = True
    constraints: list[str] = Field(default_factory=list)


class IREntity(BaseModel):
    """Persistent domain entity inferred from stateful API/UI workflows."""

    entity_id: str = Field(default_factory=lambda: new_id("ent"))
    name: str
    fields: list[IRField] = Field(default_factory=list)
    primary_key: str = "id"
    relationships: list[str] = Field(default_factory=list)
    epistemic_status: EpistemicStatus = EpistemicStatus.INFERRED
    evidence_refs: list[str] = Field(default_factory=list)


class IRState(BaseModel):
    """Abstract application or resource state in the Behavioral IR EFSM."""

    state_id: str
    label: str
    route_path: str = "/"
    state_variables: dict[str, Any] = Field(default_factory=dict)
    is_initial: bool = False
    epistemic_status: EpistemicStatus = EpistemicStatus.OBSERVED
    evidence_refs: list[str] = Field(default_factory=list)


class IRTransition(BaseModel):
    """State transition with preconditions, inputs, postconditions, and stochastic tracking."""

    transition_id: str = Field(default_factory=lambda: new_id("trn"))
    source_state: str
    target_state: str
    trigger_action: str
    endpoint_signature: str | None = None
    inputs: list[IRField] = Field(default_factory=list)
    outputs: list[IRField] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    postconditions: list[str] = Field(default_factory=list)
    observed_count: int = 1
    stochastic_variants: int = 1
    epistemic_status: EpistemicStatus = EpistemicStatus.OBSERVED
    evidence_refs: list[str] = Field(default_factory=list)


class IRRule(BaseModel):
    """Inferred business rule or validation constraint backed by evidence."""

    rule_id: str = Field(default_factory=lambda: new_id("rule"))
    name: str
    category: Literal["business_logic", "validation", "authorization", "state_guard", "pricing"]
    description: str
    predicate_expr: str
    target_endpoint: str | None = None
    epistemic_status: EpistemicStatus = EpistemicStatus.INFERRED
    confidence_basis: str = ""
    evidence_refs: list[str] = Field(default_factory=list)
    falsified_hypotheses: list[str] = Field(default_factory=list)


class IRDependency(BaseModel):
    """Causal or producer-consumer dependency between IR components."""

    source_id: str
    target_id: str
    kind: Literal["produces_id", "requires_state", "triggers_endpoint"]
    description: str = ""
    evidence_refs: list[str] = Field(default_factory=list)


class IRUnknown(BaseModel):
    """Explicitly recorded unresolved behavior or under-determined condition."""

    unknown_id: str = Field(default_factory=lambda: new_id("unk"))
    area: str
    description: str
    reason: Literal[
        "insufficient_observations",
        "budget_exhausted",
        "policy_blocked",
        "indistinguishable_hypotheses",
        "stochastic_variance",
        "unsupported_behavior",
    ]
    candidate_hypotheses: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)


class IRBoundaryInterval(BaseModel):
    """Uncertainty interval or resolved boundary discovered for a numeric rule/constraint."""

    field_name: str
    target_endpoint: str
    boundary_kind: Literal["threshold", "minimum", "maximum", "cap", "piecewise_tier"]
    lower_bound: float
    upper_bound: float
    operator: Literal[">=", ">", "<=", "<", "unresolved"] = "unresolved"
    resolved_value: float | None = None
    resolved_exact: bool = False
    resolution_tolerance: float = 0.05
    probes_used: int = 0
    inferred_rate: float | None = None
    inferred_fixed_amount: float | None = None
    rounding_mode: str = "round_half_even"
    rounding_precision: int = 2
    valid_intervals: list[list[float]] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)


class BehavioralIR(BaseModel):
    """Canonical target-independent behavioral model of an investigated application."""

    ir_version: str = "1.0"
    project_id: str
    job_id: str
    target_url: str
    states: list[IRState] = Field(default_factory=list)
    transitions: list[IRTransition] = Field(default_factory=list)
    entities: list[IREntity] = Field(default_factory=list)
    rules: list[IRRule] = Field(default_factory=list)
    dependencies: list[IRDependency] = Field(default_factory=list)
    boundary_intervals: list[IRBoundaryInterval] = Field(default_factory=list)
    unknowns: list[IRUnknown] = Field(default_factory=list)
    aalpy_dot: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
