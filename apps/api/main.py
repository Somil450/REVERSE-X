"""FastAPI application factory and exception handlers for REVERSE-X."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from adapters.database.session import DatabaseManager
from apps.api.routers import health, jobs, projects
from core.config import Settings, get_settings
from core.exceptions import ReverseXError
from core.logging import configure_logging, get_logger

logger = get_logger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    db_manager: DatabaseManager | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(level=cfg.log_level, log_format=cfg.log_format)
    cfg.ensure_directories()

    managed_db = db_manager or DatabaseManager(cfg.database_url, echo=cfg.debug)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = cfg
        app.state.db_manager = managed_db
        logger.info("api_starting", app_name=cfg.app_name, env=cfg.app_env)
        yield
        logger.info("api_shutting_down")
        if db_manager is None:
            await managed_db.dispose()

    app = FastAPI(
        title="REVERSE-X API",
        version="0.1.0",
        description="Autonomous Evidence-Driven Software Reverse Engineering Engine",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ReverseXError)
    async def handle_reverse_x_error(request: Request, exc: ReverseXError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": exc.error_code,
                "message": exc.message,
                "details": exc.details,
                "path": str(request.url.path),
            },
        )

    app.include_router(health.router)
    app.include_router(projects.router)
    app.include_router(jobs.router)
    return app


app = create_app()
