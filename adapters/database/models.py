"""SQLAlchemy ORM models for REVERSE-X persistence."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from core.domain.models import utc_now


class Base(DeclarativeBase):
    """Declarative base for all ORM entities."""


class ProjectORM(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    policy: Mapped["ScopePolicyORM"] = relationship(
        back_populates="project", cascade="all, delete-orphan", uselist=False
    )
    jobs: Mapped[list["AnalysisJobORM"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ScopePolicyORM(Base):
    __tablename__ = "scope_policies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("projects.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    allowed_domains: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    allowed_methods: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    blocked_path_patterns: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    allow_local_benchmark: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    require_approval_for_destructive: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    max_pages: Mapped[int] = mapped_column(Integer, default=25, nullable=False)
    max_actions: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    max_experiments: Mapped[int] = mapped_column(Integer, default=40, nullable=False)
    max_llm_tokens: Mapped[int] = mapped_column(Integer, default=100000, nullable=False)
    max_repair_iterations: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    exploration_options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    project: Mapped[ProjectORM] = relationship(back_populates="policy")


class AnalysisJobORM(Base):
    __tablename__ = "analysis_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    current_node: Mapped[str] = mapped_column(
        String(64), default="scope_validation", nullable=False
    )
    actions_executed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    experiments_executed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    llm_tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    paused_from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    project: Mapped[ProjectORM] = relationship(back_populates="jobs")
    events: Mapped[list["JobEventORM"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    checkpoints: Mapped[list["CheckpointORM"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobEventORM(Base):
    __tablename__ = "job_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    job: Mapped[AnalysisJobORM] = relationship(back_populates="events")


class CheckpointORM(Base):
    __tablename__ = "checkpoints"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    node_name: Mapped[str] = mapped_column(String(64), nullable=False)
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    state_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    job: Mapped[AnalysisJobORM] = relationship(back_populates="checkpoints")
