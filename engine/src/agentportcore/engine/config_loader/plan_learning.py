from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class PlanLearningMiddleware:
    """PlanLearningMiddleware — 主动学习闭环 (实施方案5.4).

    作为 deepagents hooks 回调, 非 middleware 链成员:
      - onStepFinish → _step_feedback: 每步同步记录 (不阻塞)
      - onComplete → _complete_feedback: 批量入队, run_flush_loop 每5s批量写PG
      - _on_error → 记录 error_type 到 feedback

    PG侧由应用层 APScheduler 定时任务聚合更新 plan_memory.success_rate.
    """

    FLUSH_INTERVAL = 5.0
    QUEUE_MAX = 1000

    def __init__(self, pg_pool: Any | None = None) -> None:
        self.pg_pool = pg_pool
        self._feedback_queue: deque[dict[str, Any]] = deque(maxlen=self.QUEUE_MAX)
        self._flush_task: asyncio.Task | None = None
        self._hooks: dict[str, Any] = {
            "onStepFinish": self._step_feedback,
            "onComplete": self._complete_feedback,
        }

    @property
    def hooks(self) -> dict[str, Any]:
        return self._hooks

    async def start(self) -> None:
        """启动后台批量flush协程."""
        if self._flush_task is None or self._flush_task.done():
            self._flush_task = asyncio.create_task(self.run_flush_loop())
            logger.info("[PlanLearning] flush_loop started")

    async def stop(self) -> None:
        if self._flush_task is not None and not self._flush_task.done():
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
        await self._flush_queue()
        logger.info("[PlanLearning] stopped, final flush done")

    async def run_flush_loop(self) -> None:
        """启动后立即跑, 每FLUSH_INTERVAL秒批量写一次PG."""
        while True:
            try:
                await asyncio.sleep(self.FLUSH_INTERVAL)
                await self._flush_queue()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"[PlanLearning] flush_loop error: {exc}")

    async def _flush_queue(self) -> None:
        if not self._feedback_queue:
            return
        batch = list(self._feedback_queue)
        self._feedback_queue.clear()

        pool = await self._resolve_pg_pool()
        if pool is None:
            logger.debug(f"[PlanLearning] flush skipped: no pg_pool, queue={len(batch)}")
            self._feedback_queue.extend(batch)
            return

        try:
            async with pool.acquire() as conn:
                await conn.executemany(
                    """
                    INSERT INTO plan_feedback_v20
                        (plan_id, success, feedback_score, actual_steps,
                         expected_steps, error_type, agent_used, task_type)
                    VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
                    """,
                    [
                        (
                            row.get("plan_id"),
                            row.get("success"),
                            row.get("feedback_score", 0.0),
                            row.get("actual_steps", 0),
                            row.get("expected_steps", 0),
                            row.get("error_type"),
                            row.get("agent_used", "default"),
                            row.get("task_type", "unknown"),
                        )
                        for row in batch
                    ],
                )
            logger.debug(f"[PlanLearning] flushed {len(batch)} feedback rows")
        except Exception as exc:
            logger.error(f"[PlanLearning] flush error: {exc}, queue size={len(batch)}")
            self._feedback_queue.extend(batch)

    def _step_feedback(self, state: Any) -> Any:
        """deepagents onStepFinish hook — 同步, 不阻塞."""
        if not isinstance(state, dict):
            return state
        step_count = state.get("step_count", 0)
        if step_count > 0:
            expected = state.get("expected_steps", step_count) or step_count
            state["__step_efficiency__"] = max(
                0, 1 - abs(step_count - expected) / max(expected, 1)
            )
        return state

    async def _complete_feedback(
        self, state: Any, plan_memory_ref: Any = None
    ) -> None:
        """deepagents onComplete hook — 进入批量队列, 不阻塞invoke主路径."""
        if not isinstance(state, dict):
            return
        self._feedback_queue.append({
            "plan_id": plan_memory_ref.get("id") if isinstance(plan_memory_ref, dict) and plan_memory_ref else None,
            "success": state.get("success", False),
            "feedback_score": 1.0 if state.get("success") else 0.0,
            "actual_steps": state.get("step_count", 0),
            "expected_steps": state.get("expected_steps", state.get("step_count", 0)),
            "error_type": state.get("error_type"),
            "agent_used": state.get("agent_used", "default"),
            "task_type": state.get("task_type", "unknown"),
        })

    async def recommend_agent_template(self, task_type: str) -> dict[str, Any] | None:
        """从PG agent_template_v20加载推荐Agent配置."""
        pool = await self._resolve_pg_pool()
        if pool is None:
            return None
        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    SELECT system_prompt, middleware_chain, token_budget,
                           success_rate, usage_count
                    FROM agent_template_v20
                    WHERE task_type = $1
                    ORDER BY success_rate * LOG(usage_count + 1) DESC, updated_at DESC
                    LIMIT 1
                    """,
                    task_type,
                )
            return dict(row) if row else None
        except Exception as exc:
            logger.debug(f"[PlanLearning] recommend_agent_template failed: {exc}")
            return None

    async def recommend_skills(self, task_type: str) -> list[str] | None:
        """从PG skill_usage_v20加载推荐Skills列表."""
        pool = await self._resolve_pg_pool()
        if pool is None:
            return None
        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT skill_names, success_rate, usage_count
                    FROM skill_usage_v20
                    WHERE task_type = $1
                    ORDER BY success_rate * LOG(usage_count + 1) DESC
                    LIMIT 3
                    """,
                    task_type,
                )
            if not rows:
                return None
            all_skills: set[str] = set()
            for r in rows:
                all_skills.update(r["skill_names"] or [])
            return list(all_skills) if all_skills else None
        except Exception as exc:
            logger.debug(f"[PlanLearning] recommend_skills failed: {exc}")
            return None

    async def _resolve_pg_pool(self) -> Any:
        if self.pg_pool is not None:
            return self.pg_pool
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            pool = getattr(db_manager, "pg_pool", None)
            if pool is not None:
                self.pg_pool = pool
                return pool
        except Exception:
            pass
        try:
            import asyncio
            import os

            import asyncpg
            db_url = (
                os.environ.get("AGENTPORTCORE_DATABASE_URL")
                or os.environ.get("DATABASE_URL", "")
                or os.environ.get("AGENTPORTCORE_DB_URL", "")
            )
            if not db_url:
                return None
            db_url = db_url.replace("postgresql+asyncpg://", "postgresql://").replace(
                "postgresql+psycopg://", "postgresql://"
            )
            self.pg_pool = await asyncpg.create_pool(
                db_url, min_size=1, max_size=4, command_timeout=10.0,
            )
            return self.pg_pool
        except Exception:
            return None
