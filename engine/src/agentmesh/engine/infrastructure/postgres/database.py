from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from agentmesh.engine.config.settings import get_settings
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class DatabaseManager:
    def __init__(self) -> None:
        self._engine = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None
        self._lock = asyncio.Lock()

    async def ensure_initialized(self) -> None:
        if self._engine is not None:
            return
        async with self._lock:
            if self._engine is not None:
                return
            settings = get_settings()
            self._engine = create_async_engine(
                settings.database_url,
                pool_size=settings.database_pool_size,
                max_overflow=settings.database_max_overflow,
                pool_pre_ping=settings.database_pool_pre_ping,
                pool_recycle=settings.database_pool_recycle_seconds,
                echo=False,
            )
            statement_timeout_ms = settings.database_statement_timeout_ms

            @event.listens_for(self._engine.sync_engine, "connect")
            def _set_statement_timeout(dbapi_connection, connection_record):
                try:
                    cursor = dbapi_connection.cursor()
                    cursor.execute(f"SET statement_timeout = {statement_timeout_ms}")
                    cursor.close()
                except Exception:
                    pass

            self._session_factory = async_sessionmaker(
                self._engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )

            try:
                import agentmesh.engine.infrastructure.postgres.models  # noqa: F401
                from loguru import logger as _logger

                async with self._engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)
                _logger.info("Database schema auto-created via SQLAlchemy create_all()")
            except Exception as _exc:
                from loguru import logger as _logger

                _logger.warning(f"Schema auto-create skipped (may already exist): {_exc}")

    @asynccontextmanager
    async def session(self, *, uid: str | None = None) -> AsyncIterator[AsyncSession]:
        await self.ensure_initialized()
        async with self._session_factory() as session:
            try:
                if uid is not None:
                    await session.execute(text("SELECT set_config('app.current_user', :uid, false)"), {"uid": uid})
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    @asynccontextmanager
    async def read_session(self, *, uid: str | None = None) -> AsyncIterator[AsyncSession]:
        await self.ensure_initialized()
        async with self._session_factory() as session:
            try:
                if uid is not None:
                    await session.execute(text("SELECT set_config('app.current_user', :uid, false)"), {"uid": uid})
                yield session
            except Exception:
                await session.rollback()
                raise

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None


db_manager = DatabaseManager()
