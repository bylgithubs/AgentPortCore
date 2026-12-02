from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

_shared_pool: Any = None
_shared_saver: Any = None
_lock = asyncio.Lock()
_initialized = False


async def get_shared_checkpointer() -> Any:
    global _shared_pool, _shared_saver
    if _shared_saver is not None:
        return _shared_saver

    async with _lock:
        if _shared_saver is not None:
            return _shared_saver

        try:
            from agentportcore.engine.config.settings import get_settings
            s = get_settings()
            db_url = s.database_url
        except Exception:
            db_url = None

        if db_url is None:
            from langgraph.checkpoint.memory import MemorySaver
            logger.warning("[shared_checkpointer] no database_url, using MemorySaver (fallback)")
            _shared_saver = MemorySaver()
            return _shared_saver

        try:
            try:
                from psycopg_pool import AsyncConnectionPool
            except ImportError:
                from psycopg import AsyncConnectionPool

            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            psycopg_url = db_url.replace("postgresql+asyncpg://", "postgresql://")
            psycopg_url = psycopg_url.replace("postgresql+psycopg://", "postgresql://")

            max_size = 8
            try:
                from agentportcore.engine.config.settings import get_settings
                _s = get_settings()
                max_size = getattr(_s, "checkpointer_pool_max_size", 8) or 8
            except Exception:
                pass

            from agentportcore.engine.infrastructure.postgres.connection import _SlowQueryAsyncCursor

            _shared_pool = AsyncConnectionPool(
                conninfo=psycopg_url, min_size=2, max_size=max_size, open=True,
                kwargs={"autocommit": True, "cursor_factory": _SlowQueryAsyncCursor},
            )
            await asyncio.wait_for(_shared_pool.open(), timeout=5.0)

            async with _shared_pool.connection() as conn:
                await conn.execute(
                    "CREATE TABLE IF NOT EXISTS checkpoint_blobs ("
                    "thread_id TEXT, checkpoint TEXT, blob BYTEA, "
                    "PRIMARY KEY (thread_id, checkpoint))"
                )

            _shared_saver = AsyncPostgresSaver(conn=_shared_pool)
            logger.info(f"[shared_checkpointer] AsyncPostgresSaver connected (pool min=2, max={max_size})")
            return _shared_saver

        except Exception as exc:
            logger.warning(f"[shared_checkpointer] AsyncPostgresSaver failed, fallback MemorySaver: {exc}")
            from langgraph.checkpoint.memory import MemorySaver
            _shared_saver = MemorySaver()
            return _shared_saver


def get_checkpointer_info() -> dict[str, Any]:
    if _shared_saver is None:
        return {"connected": False, "type": "none"}
    return {"connected": _shared_pool is not None, "type": type(_shared_saver).__name__}
