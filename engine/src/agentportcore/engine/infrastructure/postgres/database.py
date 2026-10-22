from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from agentportcore.engine.config.settings import get_settings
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
        self._lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def ensure_initialized(self) -> None:
        current_loop = asyncio.get_running_loop()
        if self._engine is not None and self._loop is not None and current_loop is not self._loop:
            from loguru import logger as _logger

            _logger.debug("Engine bound to a different event loop — recreating")
            self._engine = None
            self._session_factory = None
            self._lock = None
            self._loop = None
        if self._engine is not None:
            return
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._engine is not None:
                return
            import os as _os

            _url_from_env = _os.environ.get("AGENTPORTCORE_DB_URL") or _os.environ.get("DATABASE_URL", "")
            if _url_from_env:
                url = _url_from_env
            else:
                url = get_settings().database_url
            is_sqlite = url.startswith("sqlite")
            engine_kwargs: dict[str, object] = {"echo": False}
            if not is_sqlite:
                settings = get_settings()
                engine_kwargs.update(
                    {
                        "pool_size": settings.database_pool_size,
                        "max_overflow": settings.database_max_overflow,
                        "pool_pre_ping": settings.database_pool_pre_ping,
                        "pool_recycle": settings.database_pool_recycle_seconds,
                    }
                )
            self._engine = create_async_engine(url, **engine_kwargs)
            statement_timeout_ms = 30000
            try:
                statement_timeout_ms = get_settings().database_statement_timeout_ms
            except Exception:
                pass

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
            self._loop = asyncio.get_running_loop()

            try:
                import agentportcore.engine.infrastructure.postgres.models
                from loguru import logger as _logger

                migrated = False
                try:
                    from alembic import command as _alembic_cmd
                    from alembic.config import Config as _AlembicConfig

                    _alembic_cfg = _AlembicConfig()
                    _alembic_cfg.set_main_option(
                        "script_location",
                        "engine/src/agentportcore/engine/infrastructure/postgres/migrations",
                    )
                    _alembic_cfg.set_main_option("prepend_sys_path", ".")
                    _alembic_cfg.set_main_option("path_separator", "os")
                    _sync_url = url.replace("+asyncpg", "+psycopg")
                    _alembic_cfg.set_main_option("sqlalchemy.url", _sync_url)

                    def _run_alembic() -> None:
                        _alembic_cmd.upgrade(_alembic_cfg, "head")

                    loop = asyncio.get_event_loop()
                    await loop.run_in_executor(None, _run_alembic)
                    _logger.info("Schema migrated via Alembic upgrade head")
                    migrated = True
                except Exception as _alembic_exc:
                    from loguru import logger as _logger_inner

                    _logger_inner.debug(f"Alembic migration skipped: {_alembic_exc}")

                if not migrated:
                    async with self._engine.begin() as conn:
                        await conn.run_sync(Base.metadata.create_all)
                    _logger.info("Database schema auto-created via SQLAlchemy create_all() (Alembic fallback)")
            except Exception as _exc:
                from loguru import logger as _logger

                _logger.warning(f"Schema init skipped (may already exist): {_exc}")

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