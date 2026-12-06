"""Project management REST API endpoints."""

from fastapi import APIRouter, Depends, Response, status

from adapters.database.repositories import SQLAlchemyProjectRepository
from apps.api.dependencies import get_project_repo
from core.domain.models import Project, ProjectCreate, ProjectUpdate
from core.exceptions import NotFoundError

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.post("", response_model=Project, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    repo: SQLAlchemyProjectRepository = Depends(get_project_repo),
) -> Project:
    """Create a new reverse engineering project with an authorization scope policy."""
    return await repo.create(payload)


@router.get("", response_model=list[Project])
async def list_projects(
    limit: int = 50,
    offset: int = 0,
    repo: SQLAlchemyProjectRepository = Depends(get_project_repo),
) -> list[Project]:
    """List registered projects."""
    return await repo.list_all(limit=limit, offset=offset)


@router.get("/{project_id}", response_model=Project)
async def get_project(
    project_id: str,
    repo: SQLAlchemyProjectRepository = Depends(get_project_repo),
) -> Project:
    """Retrieve a single project by ID."""
    project = await repo.get(project_id)
    if project is None:
        raise NotFoundError(f"Project {project_id} not found")
    return project


@router.patch("/{project_id}", response_model=Project)
async def update_project(
    project_id: str,
    payload: ProjectUpdate,
    repo: SQLAlchemyProjectRepository = Depends(get_project_repo),
) -> Project:
    """Update a project's metadata or scope policy."""
    project = await repo.update(project_id, payload)
    if project is None:
        raise NotFoundError(f"Project {project_id} not found")
    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: str,
    repo: SQLAlchemyProjectRepository = Depends(get_project_repo),
) -> Response:
    """Delete a project and cascade its jobs."""
    deleted = await repo.delete(project_id)
    if not deleted:
        raise NotFoundError(f"Project {project_id} not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
