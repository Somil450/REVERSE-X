"""Async SQLAlchemy engine and session management."""

from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from adapters.database.models import Base


class DatabaseManager:
    """Manages SQLAlchemy async engine, session factory, and lifecycle."""

    def __init__(self, database_url: str, *, echo: bool = False) -> None:
        self.database_url = database_url
        connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
        self.engine: AsyncEngine = create_async_engine(
            database_url,
            echo=echo,
            future=True,
            connect_args=connect_args,
        )
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            class_=AsyncSession,
        )

    async def create_schema(self) -> None:
        """Create database tables and apply safe SQLite additive column migrations."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            if self.database_url.startswith("sqlite"):
                res = await conn.execute(text("PRAGMA table_info(scope_policies)"))
                cols = {row[1] for row in res.fetchall()}
                if cols and "exploration_options" not in cols:
                    await conn.execute(
                        text(
                            "ALTER TABLE scope_policies "
                            "ADD COLUMN exploration_options JSON NOT NULL DEFAULT '{}'"
                        )
                    )

    async def check_health(self) -> bool:
        """Verify active database connectivity."""
        async with self.session_factory() as session:
            result = await session.execute(text("SELECT 1"))
            return result.scalar() == 1

    async def get_session(self) -> AsyncIterator[AsyncSession]:
        """Yield an async database session."""
        async with self.session_factory() as session:
            yield session

    async def dispose(self) -> None:
        """Dispose engine connections cleanly on shutdown."""
        await self.engine.dispose()
