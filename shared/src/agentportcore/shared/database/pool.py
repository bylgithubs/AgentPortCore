from __future__ import annotations

from agentportcore.shared.config.settings import get_settings
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_async_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        s = get_settings()
        is_sqlite = s.DB_URL.startswith("sqlite")
        kwargs: dict[str, object] = {"echo": False, "future": True}
        if not is_sqlite:
            kwargs.update({"pool_size": s.DB_POOL_SIZE, "max_overflow": s.DB_MAX_OVERFLOW})
        _engine = create_async_engine(s.DB_URL, **kwargs)
    return _engine


def get_async_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_async_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


async def get_async_session():
    factory = get_async_session_factory()
    async with factory() as session:
        yield session


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
