"""Domain models for isolated sandbox execution, differential verification, and repair."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from core.domain.models import new_id, utc_now


class TraceStep(BaseModel):
    """Single HTTP/API step in a differential equivalence test trace."""

    method: str = "POST"
    path: str
    payload: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)


class DifferentialTrace(BaseModel):
    """Named sequence of steps executed against original and reconstructed targets."""

    trace_id: str = Field(default_factory=lambda: new_id("dtr"))
    name: str
    steps: list[TraceStep] = Field(default_factory=list)


class CounterexampleRecord(BaseModel):
    """Structured behavioral mismatch between original and reconstructed apps."""

    counterexample_id: str = Field(default_factory=lambda: new_id("cx"))
    trace_id: str
    step_index: int
    method: str
    path: str
    input_payload: dict[str, Any] = Field(default_factory=dict)
    original_status: int
    reconstructed_status: int
    original_body: Any = None
    reconstructed_body: Any = None
    mismatch_reason: str
    affected_rule_id: str | None = None
    resolved: bool = False


class VerificationReport(BaseModel):
    """Result of running differential verification across a trace suite."""

    run_id: str = Field(default_factory=lambda: new_id("vrun"))
    total_steps: int = 0
    passed_steps: int = 0
    match_rate: float = 0.0
    counterexamples: list[CounterexampleRecord] = Field(default_factory=list)
    executed_at: datetime = Field(default_factory=utc_now)


class RepairAttempt(BaseModel):
    """Audit record of a single bounded repair iteration."""

    iteration: int
    match_rate_before: float
    match_rate_after: float
    counterexamples_before: int
    counterexamples_after: int
    patched_rules: list[str] = Field(default_factory=list)
    regressed: bool = False
    improved: bool = False


class RepairSummary(BaseModel):
    """Complete summary of bounded counterexample-driven repair."""

    initial_report: VerificationReport
    final_report: VerificationReport
    attempts: list[RepairAttempt] = Field(default_factory=list)
    stopped_reason: str
