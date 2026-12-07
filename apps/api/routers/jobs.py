"""Analysis job lifecycle management API endpoints."""

from fastapi import APIRouter, Depends, Request, status

from adapters.database.repositories import SQLAlchemyJobRepository
from apps.api.dependencies import get_job_repo
from core.domain.models import (
    AnalysisJob,
    JobCreate,
    JobEvent,
    JobStatus,
    JobTransitionRequest,
)
from core.exceptions import InvalidStateTransitionError, NotFoundError
from core.orchestration.service import AnalysisExecutionService

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


def _maybe_exec_service(request: Request) -> AnalysisExecutionService | None:
    return getattr(request.app.state, "exec_service", None)


@router.post("", response_model=AnalysisJob, status_code=status.HTTP_201_CREATED)
async def create_job(
    payload: JobCreate,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> AnalysisJob:
    """Create an analysis job for an existing project."""
    return await repo.create(payload)


@router.get("", response_model=list[AnalysisJob])
async def list_jobs(
    project_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> list[AnalysisJob]:
    """List analysis jobs, optionally filtered by project."""
    if project_id:
        return await repo.list_by_project(project_id)
    return await repo.list_all(limit=limit, offset=offset)


@router.get("/{job_id}", response_model=AnalysisJob)
async def get_job(
    job_id: str,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> AnalysisJob:
    """Retrieve a single analysis job."""
    job = await repo.get(job_id)
    if job is None:
        raise NotFoundError(f"Analysis job {job_id} not found")
    return job


@router.post("/{job_id}/transition", response_model=AnalysisJob)
async def transition_job(
    job_id: str,
    payload: JobTransitionRequest,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> AnalysisJob:
    """Transition a job through the persistent lifecycle state machine."""
    return await repo.update_status(
        job_id,
        to_status=payload.target_status,
        reason=payload.reason,
        node_name=payload.node_name,
    )


@router.post("/{job_id}/pause", response_model=AnalysisJob)
async def pause_job(
    job_id: str,
    request: Request,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> AnalysisJob:
    """Pause an active analysis job."""
    svc = _maybe_exec_service(request)
    if svc is not None:
        svc.request_pause(job_id)
    return await repo.update_status(job_id, to_status=JobStatus.PAUSED, reason="user_requested")


@router.post("/{job_id}/resume", response_model=AnalysisJob)
async def resume_job(
    job_id: str,
    request: Request,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> AnalysisJob:
    """Resume a paused job back to its previous active phase."""
    job = await repo.get(job_id)
    if job is None:
        raise NotFoundError(f"Analysis job {job_id} not found")
    if job.status != JobStatus.PAUSED or job.paused_from_status is None:
        raise InvalidStateTransitionError(
            f"Job {job_id} cannot resume from status {job.status.value}"
        )
    updated = await repo.update_status(
        job_id,
        to_status=job.paused_from_status,
        reason="user_resumed",
    )
    svc = _maybe_exec_service(request)
    if svc is not None:
        svc.request_resume(job_id)
        svc.start_job_background(job_id)
    return updated


@router.post("/{job_id}/cancel", response_model=AnalysisJob)
async def cancel_job(
    job_id: str,
    request: Request,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> AnalysisJob:
    """Cancel an analysis job."""
    svc = _maybe_exec_service(request)
    if svc is not None:
        svc.request_cancel(job_id)
    return await repo.update_status(job_id, to_status=JobStatus.CANCELLED, reason="user_cancelled")


@router.get("/{job_id}/events", response_model=list[JobEvent])
async def list_job_events(
    job_id: str,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> list[JobEvent]:
    """List persistent lifecycle audit events for a job."""
    return await repo.list_events(job_id)
