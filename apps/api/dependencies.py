"""FastAPI dependency wiring for database and repositories."""

from fastapi import Request

from adapters.database.repositories import SQLAlchemyJobRepository, SQLAlchemyProjectRepository
from adapters.database.session import DatabaseManager


def get_db_manager(request: Request) -> DatabaseManager:
    """Retrieve DatabaseManager attached to FastAPI app state."""
    return request.app.state.db_manager  # type: ignore[no-any-return]


def get_project_repo(request: Request) -> SQLAlchemyProjectRepository:
    """Provide ProjectRepository backed by app DatabaseManager."""
    return SQLAlchemyProjectRepository(get_db_manager(request).session_factory)


def get_job_repo(request: Request) -> SQLAlchemyJobRepository:
    """Provide JobRepository backed by app DatabaseManager."""
    return SQLAlchemyJobRepository(get_db_manager(request).session_factory)
