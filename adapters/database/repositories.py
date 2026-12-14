"""SQLAlchemy concrete repositories implementing core repository protocols."""

from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from adapters.database.models import (
    AnalysisJobORM,
    CheckpointORM,
    JobEventORM,
    ProjectORM,
    ScopePolicyORM,
)
from core.domain.models import (
    AnalysisJob,
    JobCreate,
    JobEvent,
    JobStatus,
    Project,
    ProjectCreate,
    ProjectUpdate,
    ScopePolicy,
    new_id,
    utc_now,
)
from core.exceptions import NotFoundError
from core.orchestration.state_machine import JobStateMachine


def _exploration_options_from_policy(p: ScopePolicy) -> dict[str, object]:
    return {
        "exploration_mode": p.exploration_mode,
        "crawl_strategy": p.crawl_strategy,
        "max_depth": p.max_depth,
        "max_requests": p.max_requests,
        "max_duration_sec": p.max_duration_sec,
        "max_memory_mb": p.max_memory_mb,
        "worker_concurrency": p.worker_concurrency,
        "max_experiment_cost": p.max_experiment_cost,
        "max_scroll_steps": p.max_scroll_steps,
        "max_per_route_pattern": p.max_per_route_pattern,
    }


def _project_from_orm(row: ProjectORM) -> Project:
    policy_row = row.policy
    opts = dict(getattr(policy_row, "exploration_options", None) or {}) if policy_row else {}
    policy = (
        ScopePolicy(
            allowed_domains=list(policy_row.allowed_domains),
            allowed_methods=list(policy_row.allowed_methods),
            blocked_path_patterns=list(policy_row.blocked_path_patterns),
            allow_local_benchmark=policy_row.allow_local_benchmark,
            require_approval_for_destructive=policy_row.require_approval_for_destructive,
            exploration_mode=opts.get("exploration_mode", "deep_scan"),
            crawl_strategy=opts.get("crawl_strategy", "priority"),
            max_pages=policy_row.max_pages,
            max_actions=policy_row.max_actions,
            max_depth=int(opts.get("max_depth", 5)),
            max_requests=int(opts.get("max_requests", 1500)),
            max_duration_sec=int(opts.get("max_duration_sec", 300)),
            max_memory_mb=int(opts.get("max_memory_mb", 2048)),
            worker_concurrency=int(opts.get("worker_concurrency", 2)),
            max_experiments=policy_row.max_experiments,
            max_experiment_cost=float(opts.get("max_experiment_cost", 100.0)),
            max_scroll_steps=int(opts.get("max_scroll_steps", 3)),
            max_per_route_pattern=int(opts.get("max_per_route_pattern", 8)),
            max_llm_tokens=policy_row.max_llm_tokens,
            max_repair_iterations=policy_row.max_repair_iterations,
        )
        if policy_row is not None
        else ScopePolicy()
    )
    return Project(
        id=row.id,
        name=row.name,
        target_url=row.target_url,
        description=row.description,
        scope_policy=policy,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _job_from_orm(row: AnalysisJobORM) -> AnalysisJob:
    return AnalysisJob(
        id=row.id,
        project_id=row.project_id,
        status=JobStatus(row.status),
        current_node=row.current_node,
        actions_executed=row.actions_executed,
        experiments_executed=row.experiments_executed,
        llm_tokens_used=row.llm_tokens_used,
        error_message=row.error_message,
        paused_from_status=JobStatus(row.paused_from_status) if row.paused_from_status else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _event_from_orm(row: JobEventORM) -> JobEvent:
    return JobEvent(
        id=row.id,
        job_id=row.job_id,
        from_status=JobStatus(row.from_status) if row.from_status else None,
        to_status=JobStatus(row.to_status),
        event_type=row.event_type,
        payload=dict(row.payload),
        created_at=row.created_at,
    )


class SQLAlchemyProjectRepository:
    """Async SQLAlchemy implementation of ProjectRepository."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create(self, payload: ProjectCreate) -> Project:
        async with self._session_factory() as session:
            project_id = new_id("proj")
            policy = payload.scope_policy.model_copy()
            if not policy.allowed_domains:
                parsed = urlparse(payload.target_url)
                if parsed.hostname:
                    policy.allowed_domains = [parsed.hostname]

            row = ProjectORM(
                id=project_id,
                name=payload.name,
                target_url=payload.target_url,
                description=payload.description,
                policy=ScopePolicyORM(
                    id=new_id("pol"),
                    project_id=project_id,
                    allowed_domains=policy.allowed_domains,
                    allowed_methods=policy.allowed_methods,
                    blocked_path_patterns=policy.blocked_path_patterns,
                    allow_local_benchmark=policy.allow_local_benchmark,
                    require_approval_for_destructive=policy.require_approval_for_destructive,
                    max_pages=policy.max_pages,
                    max_actions=policy.max_actions,
                    max_experiments=policy.max_experiments,
                    max_llm_tokens=policy.max_llm_tokens,
                    max_repair_iterations=policy.max_repair_iterations,
                    exploration_options=_exploration_options_from_policy(policy),
                ),
            )
            session.add(row)
            await session.commit()
            await session.refresh(row, attribute_names=["policy"])
            return _project_from_orm(row)

    async def get(self, project_id: str) -> Project | None:
        async with self._session_factory() as session:
            stmt = (
                select(ProjectORM)
                .options(selectinload(ProjectORM.policy))
                .where(ProjectORM.id == project_id)
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            return _project_from_orm(row) if row is not None else None

    async def list_all(self, *, limit: int = 50, offset: int = 0) -> list[Project]:
        async with self._session_factory() as session:
            stmt = (
                select(ProjectORM)
                .options(selectinload(ProjectORM.policy))
                .order_by(ProjectORM.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [_project_from_orm(r) for r in rows]

    async def update(self, project_id: str, payload: ProjectUpdate) -> Project | None:
        async with self._session_factory() as session:
            stmt = (
                select(ProjectORM)
                .options(selectinload(ProjectORM.policy))
                .where(ProjectORM.id == project_id)
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return None

            if payload.name is not None:
                row.name = payload.name
            if payload.description is not None:
                row.description = payload.description
            if payload.scope_policy is not None and row.policy is not None:
                p = payload.scope_policy
                row.policy.allowed_domains = p.allowed_domains
                row.policy.allowed_methods = p.allowed_methods
                row.policy.blocked_path_patterns = p.blocked_path_patterns
                row.policy.allow_local_benchmark = p.allow_local_benchmark
                row.policy.require_approval_for_destructive = p.require_approval_for_destructive
                row.policy.max_pages = p.max_pages
                row.policy.max_actions = p.max_actions
                row.policy.max_experiments = p.max_experiments
                row.policy.max_llm_tokens = p.max_llm_tokens
                row.policy.max_repair_iterations = p.max_repair_iterations
                row.policy.exploration_options = _exploration_options_from_policy(p)

            row.updated_at = utc_now()
            await session.commit()
            await session.refresh(row, attribute_names=["policy"])
            return _project_from_orm(row)

    async def delete(self, project_id: str) -> bool:
        async with self._session_factory() as session:
            row = await session.get(ProjectORM, project_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True


class SQLAlchemyJobRepository:
    """Async SQLAlchemy implementation of JobRepository with state machine enforcement."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create(self, payload: JobCreate) -> AnalysisJob:
        async with self._session_factory() as session:
            project = await session.get(ProjectORM, payload.project_id)
            if project is None:
                raise NotFoundError(f"Project {payload.project_id} not found")

            job_id = new_id("job")
            initial_status = JobStatus.CREATED
            row = AnalysisJobORM(
                id=job_id,
                project_id=payload.project_id,
                status=initial_status.value,
                current_node="scope_validation",
            )
            event = JobEventORM(
                id=new_id("jevt"),
                job_id=job_id,
                from_status=None,
                to_status=initial_status.value,
                event_type="job_created",
                payload={"auto_start": payload.auto_start},
            )
            session.add(row)
            session.add(event)
            await session.commit()
            await session.refresh(row)

            if payload.auto_start:
                return await self.update_status(
                    job_id,
                    to_status=JobStatus.VALIDATING,
                    reason="auto_start requested",
                    node_name="scope_validation",
                )
            return _job_from_orm(row)

    async def get(self, job_id: str) -> AnalysisJob | None:
        async with self._session_factory() as session:
            row = await session.get(AnalysisJobORM, job_id)
            return _job_from_orm(row) if row is not None else None

    async def list_by_project(self, project_id: str) -> list[AnalysisJob]:
        async with self._session_factory() as session:
            stmt = (
                select(AnalysisJobORM)
                .where(AnalysisJobORM.project_id == project_id)
                .order_by(AnalysisJobORM.created_at.desc())
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [_job_from_orm(r) for r in rows]

    async def list_all(self, *, limit: int = 50, offset: int = 0) -> list[AnalysisJob]:
        async with self._session_factory() as session:
            stmt = (
                select(AnalysisJobORM)
                .order_by(AnalysisJobORM.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [_job_from_orm(r) for r in rows]

    async def update_status(
        self,
        job_id: str,
        *,
        to_status: JobStatus,
        reason: str = "",
        node_name: str | None = None,
        error_message: str | None = None,
    ) -> AnalysisJob:
        async with self._session_factory() as session:
            row = await session.get(AnalysisJobORM, job_id)
            if row is None:
                raise NotFoundError(f"Analysis job {job_id} not found")

            current_status = JobStatus(row.status)
            JobStateMachine.validate_transition(current_status, to_status)

            if to_status == JobStatus.PAUSED:
                row.paused_from_status = current_status.value
            elif current_status == JobStatus.PAUSED and to_status != JobStatus.CANCELLED:
                row.paused_from_status = None

            row.status = to_status.value
            if node_name is not None:
                row.current_node = node_name
            if error_message is not None:
                row.error_message = error_message
            row.updated_at = utc_now()

            event = JobEventORM(
                id=new_id("jevt"),
                job_id=job_id,
                from_status=current_status.value,
                to_status=to_status.value,
                event_type="status_transition",
                payload={"reason": reason, "node_name": row.current_node},
            )
            session.add(event)
            await session.commit()
            await session.refresh(row)
            return _job_from_orm(row)

    async def update_progress(
        self,
        job_id: str,
        *,
        node_name: str,
        actions_executed: int | None = None,
        experiments_executed: int | None = None,
    ) -> None:
        """Persist live workflow node and counter progress without firing lifecycle events."""
        async with self._session_factory() as session:
            row = await session.get(AnalysisJobORM, job_id)
            if row is None:
                return
            row.current_node = node_name
            if actions_executed is not None:
                row.actions_executed = actions_executed
            if experiments_executed is not None:
                row.experiments_executed = experiments_executed
            row.updated_at = utc_now()
            await session.commit()

    async def list_events(self, job_id: str) -> list[JobEvent]:
        async with self._session_factory() as session:
            job = await session.get(AnalysisJobORM, job_id)
            if job is None:
                raise NotFoundError(f"Analysis job {job_id} not found")
            stmt = (
                select(JobEventORM)
                .where(JobEventORM.job_id == job_id)
                .order_by(JobEventORM.created_at.asc())
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [_event_from_orm(r) for r in rows]


class SQLAlchemyCheckpointRepository:
    """Persistent checkpoint storage backing LangGraph node transitions."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def save_checkpoint(
        self,
        *,
        job_id: str,
        node_name: str,
        step_index: int,
        state_snapshot: dict[str, object],
    ) -> str:
        async with self._session_factory() as session:
            cp_id = new_id("cp")
            row = CheckpointORM(
                id=cp_id,
                job_id=job_id,
                node_name=node_name,
                step_index=step_index,
                state_snapshot=dict(state_snapshot),
            )
            session.add(row)
            await session.commit()
            return cp_id

    async def list_checkpoints(self, job_id: str) -> list[dict[str, object]]:
        async with self._session_factory() as session:
            stmt = (
                select(CheckpointORM)
                .where(CheckpointORM.job_id == job_id)
                .order_by(CheckpointORM.step_index.asc())
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    "id": r.id,
                    "node_name": r.node_name,
                    "step_index": r.step_index,
                    "state_snapshot": r.state_snapshot,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]
