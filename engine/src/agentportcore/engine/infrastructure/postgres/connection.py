"""统一数据库连接辅助 — 确保所有连接设置 app.tenant_id / app.key.

生产环境多租户隔离依赖 RLS + 会话变量 app.tenant_id，pgcrypto 加密依赖
app.key。任何直接连接数据库的代码都必须设置这两个变量，否则：
  - app.tenant_id 缺失 → RLS 策略 current_setting('app.tenant_id', true) 返回 NULL，
    租户隔离失效（所有租户数据互相可见）
  - app.key 缺失 → pgp_sym_encrypt 解密失败，加密列不可读

本模块提供统一的 connect 函数，替代各处散落的 asyncpg.connect / psycopg.connect。
"""
from __future__ import annotations

import logging
import os
import warnings
from typing import Any

logger = logging.getLogger(__name__)


def _security_options() -> dict[str, str]:
    tenant_id = os.environ.get("PG_APP_TENANT_ID", "global")
    app_key = os.environ.get("PG_APP_KEY", "")
    if not app_key:
        msg = (
            "PG_APP_KEY not set — pgcrypto encrypted columns will be NULL. "
            "Set PG_APP_KEY for production data encryption."
        )
        warnings.warn(msg, RuntimeWarning, stacklevel=2)
        logger.warning(msg)
    return {"tenant_id": tenant_id, "app_key": app_key}


async def asyncpg_connect(dsn: str, **kwargs: Any):
    """asyncpg 连接，自动 SET app.tenant_id + app.key."""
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
    return conn


def psycopg_connect(dsn: str, **kwargs: Any):
    """psycopg 同步连接，自动 SET app.tenant_id + app.key."""
    import psycopg

    opts = _security_options()
    conn = psycopg.connect(dsn, **kwargs)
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
    """psycopg 异步连接，自动 SET app.tenant_id + app.key."""
    import psycopg

    opts = _security_options()
    conn = await psycopg.AsyncConnection.connect(dsn, **kwargs)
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