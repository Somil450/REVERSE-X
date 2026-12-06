"""Standalone background worker polling CREATED jobs for horizontal extraction."""

import asyncio

from adapters.database.repositories import SQLAlchemyJobRepository, SQLAlchemyProjectRepository
from adapters.database.session import DatabaseManager
from core.config import get_settings
from core.domain.models import JobStatus
from core.logging import get_logger
from core.orchestration.service import AnalysisExecutionService

logger = get_logger(__name__)


async def run_worker_once() -> int:
    """Process any pending CREATED jobs once and return number executed."""
    settings = get_settings()
    db_mgr = DatabaseManager(settings.database_url)
    project_repo = SQLAlchemyProjectRepository(db_mgr.session_factory)
    job_repo = SQLAlchemyJobRepository(db_mgr.session_factory)
    svc = AnalysisExecutionService(settings=settings, project_repo=project_repo, job_repo=job_repo)
    processed = 0
    try:
        jobs = await job_repo.list_all(limit=25)
        for job in jobs:
            if job.status == JobStatus.CREATED:
                logger.info("worker_claiming_job", job_id=job.id)
                await svc.execute_job(job.id)
                processed += 1
    finally:
        await db_mgr.dispose()
    return processed


if __name__ == "__main__":
    count = asyncio.run(run_worker_once())
    print(f"Processed {count} job(s)")
