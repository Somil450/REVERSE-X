"""Health and readiness check endpoints."""

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from adapters.database.session import DatabaseManager
from apps.api.dependencies import get_db_manager
from core.config import get_settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    app_name: str
    environment: str
    database: str


@router.get("/health", response_model=HealthResponse)
async def liveness_check() -> HealthResponse:
    """Basic liveness probe."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        app_name=settings.app_name,
        environment=settings.app_env,
        database="not_checked",
    )


@router.get("/health/ready", response_model=HealthResponse)
async def readiness_check(
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> HealthResponse | JSONResponse:
    """Readiness probe verifying active database connectivity."""
    settings = get_settings()
    try:
        db_ok = await db_manager.check_health()
    except Exception as exc:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "degraded",
                "app_name": settings.app_name,
                "environment": settings.app_env,
                "database": f"error: {type(exc).__name__}",
            },
        )
    if not db_ok:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "degraded",
                "app_name": settings.app_name,
                "environment": settings.app_env,
                "database": "unreachable",
            },
        )
    return HealthResponse(
        status="ok",
        app_name=settings.app_name,
        environment=settings.app_env,
        database="connected",
    )
