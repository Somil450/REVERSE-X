"""Repository protocol abstractions for dependency inversion."""

from typing import Protocol

from core.domain.models import (
    AnalysisJob,
    JobCreate,
    JobEvent,
    JobStatus,
    Project,
    ProjectCreate,
    ProjectUpdate,
)


class ProjectRepository(Protocol):
    """Persistence contract for reverse engineering projects."""

    async def create(self, payload: ProjectCreate) -> Project: ...
    async def get(self, project_id: str) -> Project | None: ...
    async def list_all(self, *, limit: int = 50, offset: int = 0) -> list[Project]: ...
    async def update(self, project_id: str, payload: ProjectUpdate) -> Project | None: ...
    async def delete(self, project_id: str) -> bool: ...


class JobRepository(Protocol):
    """Persistence contract for analysis jobs and audit events."""

    async def create(self, payload: JobCreate) -> AnalysisJob: ...
    async def get(self, job_id: str) -> AnalysisJob | None: ...
    async def list_by_project(self, project_id: str) -> list[AnalysisJob]: ...
    async def list_all(self, *, limit: int = 50, offset: int = 0) -> list[AnalysisJob]: ...
    async def update_status(
        self,
        job_id: str,
        *,
        to_status: JobStatus,
        reason: str = "",
        node_name: str | None = None,
        error_message: str | None = None,
    ) -> AnalysisJob: ...
    async def list_events(self, job_id: str) -> list[JobEvent]: ...
