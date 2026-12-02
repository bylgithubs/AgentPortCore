from __future__ import annotations

import asyncio
import contextlib

from loguru import logger


async def _memory_maintenance_loop(interval_seconds: float) -> None:
    """记忆维护后台循环：定期执行质量衰减 + 低质量记忆审查归档。"""
    while True:
        try:
            await asyncio.sleep(interval_seconds)
        except asyncio.CancelledError:
            break

        try:
            from agentportcore.engine.agents.memory.quality_service import memory_quality_service

            decay_result = await memory_quality_service.decay_all()
            logger.info(f"[memory_maintenance] decay_all done: {decay_result}")
        except Exception as exc:
            logger.debug(f"[memory_maintenance] decay_all failed: {exc}")

        try:
            from agentportcore.engine.agents.memory.critic import memory_critic
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            async with db_manager.read_session(uid="maintenance") as session:
                result = await session.execute(
                    text("SELECT DISTINCT uid FROM agent_memory_entries WHERE is_archived = FALSE")
                )
                uids = [row[0] for row in result.fetchall()]

            for uid in uids:
                try:
                    critic = memory_critic.__class__(uid=uid)
                    reviewed = await critic.review_low_quality(limit=50)
                    if reviewed:
                        logger.info(f"[memory_maintenance] critic reviewed uid={uid}, count={len(reviewed)}")
                except Exception as exc:
                    logger.debug(f"[memory_maintenance] critic review uid={uid} failed: {exc}")
        except Exception as exc:
            logger.debug(f"[memory_maintenance] critic loop failed: {exc}")


async def start_janitor_loop(*, interval_seconds: float | None = None) -> asyncio.Task:
    """启动记忆维护后台循环。

    Args:
        interval_seconds: 维护间隔, None 则从配置读取 (默认 24h).

    Returns:
        asyncio.Task 对象, 调用方需持有引用避免 GC.
    """
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    if interval_seconds is None:
        interval_seconds = float(settings.memory_critic_run_interval_hours) * 3600.0

    task = asyncio.create_task(_memory_maintenance_loop(interval_seconds))
    logger.info(f"[memory_maintenance] janitor loop started (interval={interval_seconds}s)")
    return task


async def stop_janitor_loop(task: asyncio.Task | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    logger.info("[memory_maintenance] janitor loop stopped")


__all__ = ["start_janitor_loop", "stop_janitor_loop"]
