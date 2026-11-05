"""SwarmV20 checkpoint cleanup — 定期 prune 过期 checkpoint.

问题:
  AsyncPostgresSaver 每次 run 都会写入多条 checkpoint (Send 并行 → 多 step 写入).
  长期运行后 checkpoint_blobs / checkpoint_writes 表会无限增长.

方案 (LangGraph 原生):
  AsyncPostgresSaver.aprune(thread_ids, strategy='keep_latest')
    - 'keep_latest': 每个 thread 保留最新 checkpoint 版本, 删除中间 step 的临时 checkpoint
    - 'delete': 彻底删除指定 thread 的所有 checkpoint

本模块:
  1. 后台 asyncio task, 每 CHECKUP_INTERVAL_SECONDS 扫描 checkpoint_blobs
  2. 对存活超过 MAX_THREAD_TTL_HOURS 的 thread 执行 prune(keep_latest)
  3. 对存活超过 MAX_THREAD_DELETE_HOURS 的 thread 执行 prune(delete)
  4. 通过 build_swarm_graph 返回的 graph.checkpointer 获取 AsyncPostgresSaver 实例

配置 (settings.py):
  - swarm_v20_checkpoint_cleanup_enabled: bool (默认 True)
  - swarm_v20_checkpoint_cleanup_interval_seconds: int (默认 3600)
  - swarm_v20_checkpoint_ttl_hours: int (默认 72, keep_latest 阈值)
  - swarm_v20_checkpoint_delete_hours: int (默认 168, delete 阈值, 7 天)

⚠️ 注意:
  SwarmState / OrchestratorState 均已启用 DeltaChannel (messages / completed_agents / subagent_runs / artifacts / conversation_history / task_results / nested_results 字段).
  DeltaChannel checkpoint 由 AsyncPostgresSaver 自动处理 _DeltaSnapshot (含 reducer snapshot + base + writes),
  keep_latest 仅保留最新 checkpoint, async delete 走 SQL CASCADE, 不会留下孤儿 writes, 安全.

Usage:
  from agentportcore.engine.agents.swarm_v20.checkpoint_cleanup import start_checkpoint_cleanup
  cleanup_task = await start_checkpoint_cleanup(checkpointer_instance)
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from typing import Any

from loguru import logger

_CHECKUP_INTERVAL_SECONDS = 3600
_MAX_THREAD_TTL_HOURS = 72
_MAX_THREAD_DELETE_HOURS = 168
_BATCH_SIZE = 200


async def _get_expired_threads(
    checkpointer: Any,
    ttl_hours: int,
    delete_hours: int,
) -> tuple[list[str], list[str]]:
    """从 checkpoint_blobs 查出过期的 thread_ids.

    Returns:
        (prune_thread_ids, delete_thread_ids) — 两个互不重叠的列表
    """
    prune_ids: list[str] = []
    delete_ids: list[str] = []

    if not hasattr(checkpointer, "_pool"):
        return prune_ids, delete_ids

    try:
        pool = checkpointer._pool
        async with pool.acquire() as conn:
            prune_cutoff = datetime.utcnow() - timedelta(hours=ttl_hours)
            delete_cutoff = datetime.utcnow() - timedelta(hours=delete_hours)

            rows = await conn.fetch(
                """
                SELECT thread_id, MAX(created_at) as last_seen
                FROM checkpoint_blobs
                GROUP BY thread_id
                """
            )

            for r in rows:
                last_seen: datetime = r["last_seen"]
                tid: str = r["thread_id"]
                if last_seen < delete_cutoff:
                    delete_ids.append(tid)
                elif last_seen < prune_cutoff:
                    prune_ids.append(tid)
    except Exception as exc:
        logger.debug(f"[checkpoint_cleanup] _get_expired_threads error: {exc}")

    return prune_ids, delete_ids


async def _run_single_cleanup_cycle(checkpointer: Any) -> None:
    """执行一次清理循环."""
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        ttl = getattr(s, "swarm_v20_checkpoint_ttl_hours", _MAX_THREAD_TTL_HOURS)
        delete_h = getattr(s, "swarm_v20_checkpoint_delete_hours", _MAX_THREAD_DELETE_HOURS)
        interval = getattr(s, "swarm_v20_checkpoint_cleanup_interval_seconds", _CHECKUP_INTERVAL_SECONDS)
    except Exception:
        ttl, delete_h, interval = _MAX_THREAD_TTL_HOURS, _MAX_THREAD_DELETE_HOURS, _CHECKUP_INTERVAL_SECONDS

    if not hasattr(checkpointer, "aprune"):
        logger.warning("[checkpoint_cleanup] checkpointer has no aprune() — cleanup skipped")
        return

    prune_ids, delete_ids = await _get_expired_threads(checkpointer, ttl, delete_h)

    total_pruned = 0
    total_deleted = 0

    if prune_ids:
        for i in range(0, len(prune_ids), _BATCH_SIZE):
            batch = prune_ids[i : i + _BATCH_SIZE]
            try:
                await checkpointer.aprune(batch, strategy="keep_latest")
                total_pruned += len(batch)
            except Exception as exc:
                logger.warning(f"[checkpoint_cleanup] prune batch error: {exc}")

    if delete_ids:
        for i in range(0, len(delete_ids), _BATCH_SIZE):
            batch = delete_ids[i : i + _BATCH_SIZE]
            try:
                await checkpointer.aprune(batch, strategy="delete")
                total_deleted += len(batch)
            except Exception as exc:
                logger.warning(f"[checkpoint_cleanup] delete batch error: {exc}")

    if total_pruned or total_deleted:
        logger.info(
            f"[checkpoint_cleanup] cycle complete: prune(keep_latest)={total_pruned}, "
            f"delete(delete)={total_deleted}, "
            f"interval={interval}s, ttl={ttl}h, delete={delete_h}h"
        )
    else:
        logger.debug(f"[checkpoint_cleanup] no expired threads (ttl={ttl}h, delete={delete_h}h)")


async def start_checkpoint_cleanup(checkpointer: Any) -> asyncio.Task | None:
    """启动后台 checkpoint cleanup task.

    Returns:
        asyncio.Task 对象, 或 None (当 settings 禁用时)
    """
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        enabled = getattr(s, "swarm_v20_checkpoint_cleanup_enabled", True)
        interval = getattr(s, "swarm_v20_checkpoint_cleanup_interval_seconds", _CHECKUP_INTERVAL_SECONDS)
    except Exception:
        enabled, interval = True, _CHECKUP_INTERVAL_SECONDS

    if not enabled:
        logger.info("[checkpoint_cleanup] disabled via settings — skipping")
        return None

    if not hasattr(checkpointer, "aprune"):
        logger.warning("[checkpoint_cleanup] checkpointer type unsupported — cleanup not started")
        return None

    async def _cleanup_loop() -> None:
        logger.info(f"[checkpoint_cleanup] background task started (interval={interval}s)")
        while True:
            try:
                await _run_single_cleanup_cycle(checkpointer)
            except asyncio.CancelledError:
                logger.info("[checkpoint_cleanup] background task cancelled")
                return
            except Exception as exc:
                logger.warning(f"[checkpoint_cleanup] cycle error: {exc}")
            await asyncio.sleep(interval)

    task = asyncio.create_task(_cleanup_loop(), name="swarm_v20-checkpoint-cleanup")
    return task