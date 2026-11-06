from __future__ import annotations

import asyncio
import hashlib
from contextlib import asynccontextmanager
from typing import AsyncIterator

from loguru import logger


def _key_to_bigint(key: str) -> int:
    """将字符串 key 稳定映射到 int8 范围 (pg_advisory_lock 需要 bigint)."""
    digest = hashlib.md5(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@asynccontextmanager
async def pg_advisory_lock(key: str, *, timeout_seconds: float = 10.0) -> AsyncIterator[bool]:
    """基于 pg_advisory_lock 的分布式互斥锁（方案 1.3 分布式执行）.

    使用 pg_try_advisory_xact_lock 非阻塞尝试获取锁，
    获取失败时返回 False（不抛异常），由调用方决定重试或放弃.

    用法:
        async with pg_advisory_lock(f"task:{run_id}") as acquired:
            if not acquired:
                return  # 其他 Worker 已认领
            ... 执行任务 ...
    """
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from sqlalchemy import text

    lock_id = _key_to_bigint(key)
    acquired = False
    deadline = asyncio.get_event_loop().time() + timeout_seconds

    while not acquired and asyncio.get_event_loop().time() < deadline:
        try:
            async with db_manager.session() as db:
                result = await db.execute(
                    text("SELECT pg_try_advisory_xact_lock(:lock_id)"),
                    {"lock_id": lock_id},
                )
                acquired = bool(result.scalar())
                if acquired:
                    logger.debug(f"[advisory_lock] acquired key={key}")
                    break
        except Exception as exc:
            logger.debug(f"[advisory_lock] try error: {exc}")
            break
        if not acquired:
            await asyncio.sleep(0.05)

    try:
        yield acquired
    finally:
        if acquired:
            logger.debug(f"[advisory_lock] released key={key}")