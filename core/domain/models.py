"""Core domain models for projects, policies, jobs, and epistemic metadata."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from urllib.parse import urlparse
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    """Generate a prefixed unique identifier."""
    return f"{prefix}_{uuid4().hex[:16]}"


class EpistemicStatus(StrEnum):
    """Distinguishes directly observed facts from inferred or unresolved items."""

    OBSERVED = "observed"
    INFERRED = "inferred"
    UNRESOLVED = "unresolved"


class JobStatus(StrEnum):
    """Persistent lifecycle states for an analysis job."""

    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    EXPLORING = "EXPLORING"
    LEARNING = "LEARNING"
    RECONSTRUCTING = "RECONSTRUCTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class ScopePolicy(BaseModel):
    """Authorization boundaries and resource budgets for target investigation."""

    allowed_domains: list[str] = Field(default_factory=list)
    allowed_methods: list[str] = Field(default_factory=lambda: ["GET", "POST", "PUT", "PATCH"])
    blocked_path_patterns: list[str] = Field(default_factory=lambda: ["/__bench/"])
    allow_local_benchmark: bool = False
    require_approval_for_destructive: bool = True
    exploration_mode: Literal["quick_scan", "deep_scan", "maximum_coverage"] = "deep_scan"
    crawl_strategy: Literal["bfs", "dfs", "priority"] = "priority"
    max_pages: int = Field(default=50, ge=1, le=5000)
    max_actions: int = Field(default=150, ge=1, le=20000)
    max_depth: int = Field(default=5, ge=0, le=25)
    max_requests: int = Field(default=1500, ge=1, le=50000)
    max_duration_sec: int = Field(default=300, ge=5, le=7200)
    max_memory_mb: int = Field(default=2048, ge=128, le=16384)
    worker_concurrency: int = Field(default=2, ge=1, le=16)
    max_experiments: int = Field(default=40, ge=1, le=1000)
    max_experiment_cost: float = Field(default=100.0, ge=1.0, le=10000.0)
    max_scroll_steps: int = Field(default=3, ge=0, le=20)
    max_per_route_pattern: int = Field(default=8, ge=1, le=1000)
    max_llm_tokens: int = Field(default=100000, ge=0, le=10_000_000)
    max_repair_iterations: int = Field(default=5, ge=0, le=50)

    @field_validator("allowed_methods")
    @classmethod
    def normalize_methods(cls, methods: list[str]) -> list[str]:
        return [m.upper().strip() for m in methods if m.strip()]


class AuthorizeOriginsRequest(BaseModel):
    """Payload approving one or more discovered origins and optionally resuming exploration."""

    origins: list[str] = Field(..., min_length=1)
    resume: bool = True


class ProjectBase(BaseModel):
    """Shared fields for project creation and storage."""

    name: str = Field(..., min_length=1, max_length=120)
    target_url: str = Field(..., min_length=8, max_length=2048)
    description: str = Field(default="", max_length=2000)
    scope_policy: ScopePolicy = Field(default_factory=ScopePolicy)

    @field_validator("target_url")
    @classmethod
    def validate_target_url(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("target_url must be a valid http:// or https:// URL")
        return value.strip()


class ProjectCreate(ProjectBase):
    """Payload to register a new reverse engineering project."""


class ProjectUpdate(BaseModel):
    """Partial update payload for an existing project."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    scope_policy: ScopePolicy | None = None


class Project(ProjectBase):
    """Persisted reverse engineering project."""

    id: str = Field(default_factory=lambda: new_id("proj"))
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class JobCreate(BaseModel):
    """Payload to create an analysis job for a project."""

    project_id: str
    auto_start: bool = False


class JobTransitionRequest(BaseModel):
    """Payload to trigger a lifecycle transition on an existing job."""

    target_status: JobStatus
    reason: str = Field(default="", max_length=500)
    node_name: str | None = None


class JobEvent(BaseModel):
    """Audit event recording job state changes or milestones."""

    id: str = Field(default_factory=lambda: new_id("jevt"))
    job_id: str
    from_status: JobStatus | None = None
    to_status: JobStatus
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class AnalysisJob(BaseModel):
    """Persistent analysis job tracked across all pipeline stages."""

    id: str = Field(default_factory=lambda: new_id("job"))
    project_id: str
    status: JobStatus = JobStatus.CREATED
    current_node: str = "scope_validation"
    actions_executed: int = Field(default=0, ge=0)
    experiments_executed: int = Field(default=0, ge=0)
    llm_tokens_used: int = Field(default=0, ge=0)
    error_message: str | None = None
    paused_from_status: JobStatus | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
