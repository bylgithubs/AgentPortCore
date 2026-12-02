"""统一数据库连接辅助 — 确保所有连接设置 app.tenant_id / app.key.

生产环境多租户隔离依赖 RLS + 会话变量 app.tenant_id，pgcrypto 加密依赖
app.key。任何直接连接数据库的代码都必须设置这两个变量，否则：
  - app.tenant_id 缺失 → RLS 策略 current_setting('app.tenant_id', true) 返回 NULL，
    租户隔离失效（所有租户数据互相可见）
  - app.key 缺失 → pgp_sym_encrypt 解密失败，加密列不可读

本模块提供统一的 connect 函数，替代各处散落的 asyncpg.connect / psycopg.connect。
同时提供慢查询标记能力，超过 slow_query_threshold_ms 的查询自动记录日志。
慢查询标记在连接层通过 cursor_factory 自动注入，无需业务代码手动包裹。
"""
from __future__ import annotations

import contextlib
import logging
import os
import time
import warnings
from typing import Any

logger = logging.getLogger(__name__)


def _slow_query_threshold_ms() -> int:
    try:
        from agentportcore.engine.config.settings import get_settings

        return get_settings().slow_query_threshold_ms
    except Exception:
        return 1000


def _log_slow_query(query: str, elapsed_ms: float, threshold_ms: int) -> None:
    if elapsed_ms >= threshold_ms:
        logger.warning(
            f"[SlowQuery] {elapsed_ms:.0f}ms >= {threshold_ms}ms | "
            f"query={(query or '')[:200]}"
        )


@contextlib.contextmanager
def slow_query_logger(query: str, *, threshold_ms: int | None = None):
    """慢查询标记上下文管理器 — 记录超过阈值的PG查询.

    Usage:
        with slow_query_logger("SELECT * FROM users"):
            cur.execute("SELECT * FROM users")

    超过 threshold_ms (默认从 settings.slow_query_threshold_ms 读取) 的查询
    会以 WARNING 级别记录到日志，便于运维定位慢查询.
    """
    threshold = threshold_ms if threshold_ms is not None else _slow_query_threshold_ms()
    start = time.monotonic()
    try:
        yield
    finally:
        elapsed_ms = (time.monotonic() - start) * 1000
        _log_slow_query(query, elapsed_ms, threshold)


def _security_options() -> dict[str, str]:
    tenant_id = os.environ.get("PG_APP_TENANT_ID", "global")
    try:
        from agentportcore.engine.infrastructure.secret_manager import get_pg_app_key

        app_key = get_pg_app_key()
    except Exception as exc:
        app_key = ""
        msg = (
            f"app.key unavailable ({exc}); pgcrypto encrypted columns will be NULL. "
            "Set AGENTPORTCORE_SECRET_MASTER_KEY (or PG_APP_KEY) for production data encryption."
        )
        warnings.warn(msg, RuntimeWarning, stacklevel=2)
        logger.warning(msg)
    if not app_key:
        msg = (
            "app.key not set — pgcrypto encrypted columns will be NULL. "
            "Set AGENTPORTCORE_SECRET_MASTER_KEY (or PG_APP_KEY) for production data encryption."
        )
        warnings.warn(msg, RuntimeWarning, stacklevel=2)
        logger.warning(msg)
    return {"tenant_id": tenant_id, "app_key": app_key}


async def asyncpg_connect(dsn: str, **kwargs: Any):
    """asyncpg 连接，自动 SET app.tenant_id + app.key + 慢查询标记.

    通过包装 connection 的 execute/fetch 系列方法，自动记录超过阈值的查询.
    """
    import asyncpg

    opts = _security_options()
    conn = await asyncpg.connect(dsn, **kwargs)
    try:
        await conn.execute(f"SET app.tenant_id = '{opts['tenant_id']}'")
        if opts["app_key"]:
            await conn.execute(f"SET app.key = '{opts['app_key']}'")
    except Exception:
        await conn.close()
        raise

    threshold = _slow_query_threshold_ms()
    return _SlowQueryAsyncpgConnection(conn, threshold)


class _SlowQueryAsyncpgConnection:
    """asyncpg Connection 包装器，自动记录慢查询.

    asyncpg 的 Connection 是 Cython 扩展类，属性只读，无法直接 monkey-patch
    方法，因此用包装器委托调用。
    """

    def __init__(self, conn, threshold_ms: int):
        self._conn = conn
        self._threshold = threshold_ms

    def __getattr__(self, name):
        return getattr(self._conn, name)

    async def execute(self, query, *args, **kwargs):
        start = time.monotonic()
        try:
            return await self._conn.execute(query, *args, **kwargs)
        finally:
            _log_slow_query(query, (time.monotonic() - start) * 1000, self._threshold)

    async def fetch(self, query, *args, **kwargs):
        start = time.monotonic()
        try:
            return await self._conn.fetch(query, *args, **kwargs)
        finally:
            _log_slow_query(query, (time.monotonic() - start) * 1000, self._threshold)

    async def fetchrow(self, query, *args, **kwargs):
        start = time.monotonic()
        try:
            return await self._conn.fetchrow(query, *args, **kwargs)
        finally:
            _log_slow_query(query, (time.monotonic() - start) * 1000, self._threshold)

    async def fetchval(self, query, *args, **kwargs):
        start = time.monotonic()
        try:
            return await self._conn.fetchval(query, *args, **kwargs)
        finally:
            _log_slow_query(query, (time.monotonic() - start) * 1000, self._threshold)


def _make_slow_query_cursor_sync():
    from psycopg import Cursor as _PsycopgCursor

    class _SlowQueryCursor(_PsycopgCursor):
        def execute(self, query, params=None, *args, **kwargs):
            start = time.monotonic()
            try:
                return super().execute(query, params, *args, **kwargs)
            finally:
                _log_slow_query(
                    query, (time.monotonic() - start) * 1000, _slow_query_threshold_ms()
                )

    return _SlowQueryCursor


def _make_slow_query_cursor_async():
    from psycopg import AsyncCursor as _PsycopgAsyncCursor

    class _SlowQueryAsyncCursor(_PsycopgAsyncCursor):
        async def execute(self, query, params=None, *args, **kwargs):
            start = time.monotonic()
            try:
                return await super().execute(query, params, *args, **kwargs)
            finally:
                _log_slow_query(
                    query, (time.monotonic() - start) * 1000, _slow_query_threshold_ms()
                )

    return _SlowQueryAsyncCursor


_SlowQueryCursor = _make_slow_query_cursor_sync()
_SlowQueryAsyncCursor = _make_slow_query_cursor_async()


def psycopg_connect(dsn: str, **kwargs: Any):
    """psycopg 同步连接，自动 SET app.tenant_id + app.key + 慢查询标记.

    通过 cursor_factory 注入 SlowQueryCursor，所有 execute 自动记录慢查询.
    """
    import psycopg

    opts = _security_options()
    if "cursor_factory" in kwargs:
        kwargs.pop("cursor_factory")
    conn = psycopg.connect(dsn, cursor_factory=_SlowQueryCursor, **kwargs)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET app.tenant_id = '{opts['tenant_id']}'")
            if opts["app_key"]:
                cur.execute(f"SET app.key = '{opts['app_key']}'")
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


async def psycopg_async_connect(dsn: str, **kwargs: Any):
    """psycopg 异步连接，自动 SET app.tenant_id + app.key + 慢查询标记.

    通过 cursor_factory 注入 SlowQueryAsyncCursor，所有 execute 自动记录慢查询.
    """
    import psycopg

    opts = _security_options()
    if "cursor_factory" in kwargs:
        kwargs.pop("cursor_factory")
    conn = await psycopg.AsyncConnection.connect(dsn, cursor_factory=_SlowQueryAsyncCursor, **kwargs)
    try:
        async with conn.cursor() as cur:
            await cur.execute(f"SET app.tenant_id = '{opts['tenant_id']}'")
            if opts["app_key"]:
                await cur.execute(f"SET app.key = '{opts['app_key']}'")
        await conn.commit()
    except Exception:
        await conn.close()
        raise
    return conn
