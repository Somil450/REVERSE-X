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


def _resolve_recon(
    job_id: str, project_id: str, ws: dict[str, Any], svc: AnalysisExecutionService
) -> dict[str, Any] | None:
    recon = ws.get("reconstruction")
    if isinstance(recon, dict) and recon.get("project_dir"):
        return recon
    return svc.resolve_disk_reconstruction(project_id, job_id)


def _is_exportable_source(rel: str) -> bool:
    parts = rel.split("/")
    if any(p in {"node_modules", "dist", "__pycache__", ".pytest_cache"} for p in parts):
        return False
    fname = parts[-1]
    return not (
        fname.endswith(".db")
        or fname in {"preview_backend.log", "preview_frontend.log", "sandbox.log"}
    )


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

    # Enumerate generated source files safely if reconstruction completed (with disk fallback)
    files: list[str] = []
    recon = _resolve_recon(job_id, job.project_id, ws, svc)
    if recon is not None and recon.get("project_dir"):
        ws = {**ws, "reconstruction": recon}
        pdir = Path(str(recon["project_dir"]))
        if pdir.exists():
            for f in pdir.rglob("*"):
                if f.is_file():
                    rel = str(f.relative_to(pdir)).replace("\\", "/")
                    if _is_exportable_source(rel):
                        files.append(rel)
            files.sort()
    return {**ws, "job": job.model_dump(mode="json"), "generated_files": files}


@router.get("/api/v1/jobs/{job_id}/files")
async def read_generated_file(
    job_id: str,
    path: str,
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> dict[str, str]:
    """Read a generated artifact file with strict path-traversal containment."""
    job = await repo.get(job_id)
    if job is None:
        raise NotFoundError(f"Analysis job {job_id} not found")
    ws = svc.get_workspace(job_id)
    recon = _resolve_recon(job_id, job.project_id, ws, svc)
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
    repo: SQLAlchemyJobRepository = Depends(get_job_repo),
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> FileResponse:
    """Download the complete reconstructed project archive (.zip)."""
    job = await repo.get(job_id)
    if job is None:
        raise NotFoundError(f"Analysis job {job_id} not found")
    ws = svc.get_workspace(job_id)
    recon = _resolve_recon(job_id, job.project_id, ws, svc)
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


@router.post("/api/v1/jobs/{job_id}/preview/start")
async def start_reconstructed_preview(
    job_id: str,
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> dict[str, Any]:
    """Build and start a live local preview of the reconstructed backend and React UI."""
    try:
        return await svc.start_preview(job_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/api/v1/jobs/{job_id}/preview")
async def get_reconstructed_preview(
    job_id: str,
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> dict[str, Any]:
    """Inspect status and URLs of a live reconstructed project preview."""
    return svc.get_preview(job_id)


@router.post("/api/v1/jobs/{job_id}/preview/stop")
async def stop_reconstructed_preview(
    job_id: str,
    svc: AnalysisExecutionService = Depends(get_exec_service),
) -> dict[str, Any]:
    """Terminate running reconstructed backend and frontend preview servers."""
    return svc.stop_preview(job_id)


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
