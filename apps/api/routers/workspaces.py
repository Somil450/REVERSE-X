"""Workspace inspection, generated file explorer, archive export, and live WS APIs."""

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from adapters.database.repositories import SQLAlchemyJobRepository, SQLAlchemyProjectRepository
from apps.api.dependencies import get_job_repo, get_project_repo
from core.domain.models import AuthorizeOriginsRequest
from core.exceptions import NotFoundError, PolicyViolationError
from core.orchestration.service import AnalysisExecutionService
from core.security.guardrails import SlidingWindowRateLimiter

router = APIRouter(tags=["workspaces"])
_RUN_RATE_LIMITER = SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0)


def get_exec_service(request: Request) -> AnalysisExecutionService:
    return request.app.state.exec_service  # type: ignore[no-any-return]


@router.post("/api/v1/jobs/{job_id}/run")
async def run_job(
    job_id: str,
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> dict[str, str]:
    """Start autonomous execution of a registered analysis job in the background."""
    if not _RUN_RATE_LIMITER.allow(f"run:{job_id}"):
        raise HTTPException(status_code=429, detail="Job execution rate limit exceeded")
    svc.start_job_background(job_id)
    return {"job_id": job_id, "status": "scheduled"}


@router.post("/api/v1/jobs/{job_id}/authorize-origins")
async def authorize_origins(
    job_id: str,
    payload: AuthorizeOriginsRequest,
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> dict[str, Any]:
    """Approve one or more discovered origins and optionally resume exploration."""
    return await svc.authorize_origins(job_id, payload.origins, resume=payload.resume)


@router.get("/api/v1/jobs/{job_id}/workspace")
async def get_job_workspace(
    job_id: str,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> dict[str, Any]:
    """Retrieve real discovery, network, evidence, Behavioral IR, and verification data."""
    job = await repo.get(job_id)
    if job is None:
        raise NotFoundError(f"Analysis job {job_id} not found")
    ws = svc.get_workspace(job_id)

    # Enumerate generated source files safely if reconstruction completed
    files: list[str] = []
    recon = ws.get("reconstruction")
    if isinstance(recon, dict) and recon.get("project_dir"):
        pdir = Path(str(recon["project_dir"]))
        if pdir.exists():
            files = sorted(
                str(f.relative_to(pdir)).replace("\\", "/")
                for f in pdir.rglob("*")
                if f.is_file() and "sandbox_isolated.db" not in f.name
            )
    return {**ws, "job": job.model_dump(mode="json"), "generated_files": files}


@router.get("/api/v1/jobs/{job_id}/files")
async def read_generated_file(
    job_id: str,
    path: str,
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> dict[str, str]:
    """Read a generated artifact file with strict path-traversal containment."""
    ws = svc.get_workspace(job_id)
    recon = ws.get("reconstruction")
    if not isinstance(recon, dict) or not recon.get("project_dir"):
        raise NotFoundError("No reconstructed project artifacts exist for this job")

    root = Path(str(recon["project_dir"])).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise PolicyViolationError("Requested file path is outside reconstructed project root")
    return {"path": path, "content": target.read_text(encoding="utf-8", errors="replace")}


@router.get("/api/v1/jobs/{job_id}/export")
async def download_export_archive(
    job_id: str,
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> FileResponse:
    """Download the complete reconstructed project archive (.zip)."""
    ws = svc.get_workspace(job_id)
    recon = ws.get("reconstruction")
    if not isinstance(recon, dict) or not recon.get("archive_path"):
        raise HTTPException(status_code=404, detail="Export archive not yet generated")
    archive = Path(str(recon["archive_path"]))
    if not archive.exists():
        raise HTTPException(status_code=404, detail="Export archive file missing")
    return FileResponse(
        path=archive,
        filename=archive.name,
        media_type="application/zip",
    )


@router.get("/api/v1/system/metrics")
async def get_system_metrics(
    projects_repo: SQLAlchemyProjectRepository = Depends(get_project_repo),
    jobs_repo: SQLAlchemyJobRepository = Depends(get_job_repo),
) -> dict[str, Any]:
    """Return actual persisted project and job counts across lifecycle states."""
    projects = await projects_repo.list_all(limit=500)
    jobs = await jobs_repo.list_all(limit=500)
    status_counts: dict[str, int] = {}
    for j in jobs:
        status_counts[j.status.value] = status_counts.get(j.status.value, 0) + 1
    return {
        "total_projects": len(projects),
        "total_jobs": len(jobs),
        "jobs_by_status": status_counts,
    }


@router.websocket("/api/v1/jobs/{job_id}/ws")
async def job_live_stream(websocket: WebSocket, job_id: str) -> None:
    """Stream real-time analysis lifecycle and observation events."""
    svc: AnalysisExecutionService = websocket.app.state.exec_service
    await svc.broadcaster.connect(job_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        svc.broadcaster.disconnect(job_id, websocket)
