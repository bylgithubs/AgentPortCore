from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class PlanLearningMiddleware:
    """PlanLearning 主动学习闭环 (作为 deepagents hooks 回调, 非 middleware 链成员)

    onStepFinish → step_feedback: 每步同步记录(不阻塞)
    onComplete → asyncio.create_task(_complete_feedback): 批量入队, run_flush_loop 每5s批量写PG
    onError → 记录 error_type 到 feedback

    PlanLearning pg_cron 定时任务:
      - 每小时更新 plan_memory.success_rate
      - 每6小时更新 agent_template.success_rate
      - pg_cron 在PG主节点自动执行, 零自研
    """

    FLUSH_INTERVAL = 5.0
    QUEUE_MAX = 1000

    def __init__(self, pg_pool: Any | None = None) -> None:
        self.pg_pool = pg_pool
        self._feedback_queue: deque[dict[str, Any]] = deque(maxlen=self.QUEUE_MAX)
        self._skill_usage_queue: deque[dict[str, Any]] = deque(maxlen=self.QUEUE_MAX)
        self._flush_task: asyncio.Task | None = None

    def start(self) -> None:
        if self._flush_task is None or self._flush_task.done():
            self._flush_task = asyncio.create_task(self.run_flush_loop())

    async def stop(self) -> None:
        if self._flush_task is not None and not self._flush_task.done():
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
        await self._flush_queue()
        logger.info("[PlanLearning] stopped")

    async def run_flush_loop(self) -> None:
        while True:
            await asyncio.sleep(self.FLUSH_INTERVAL)
            await self._flush_queue()

    async def _flush_queue(self) -> None:
        if not self._feedback_queue and not self._skill_usage_queue:
            return

        feedback_batch = list(self._feedback_queue)
        skill_batch = list(self._skill_usage_queue)
        self._feedback_queue.clear()
        self._skill_usage_queue.clear()

        if self.pg_pool is None:
            logger.debug(
                f"[PlanLearning] flush skipped (no pg_pool): feedback={len(feedback_batch)}, skill={len(skill_batch)}"
            )
            return

        try:
            async with self.pg_pool.acquire() as conn:
                if feedback_batch:
                    await conn.executemany(
                        """
                        INSERT INTO plan_feedback_v20
                            (plan_id, tenant_id, success, feedback_score, actual_steps,
                             expected_steps, error_type, agent_used, task_type)
                        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                        """,
                        [
                            (
                                row.get("plan_id"),
                                row.get("tenant_id", "global"),
                                row.get("success", False),
                                row.get("feedback_score", 0.0),
                                row.get("actual_steps", 0),
                                row.get("expected_steps", 0),
                                row.get("error_type"),
                                row.get("agent_used", "default"),
                                row.get("task_type", "unknown"),
                            )
                            for row in feedback_batch
                        ],
                    )
                if skill_batch:
                    await conn.executemany(
                        """
                        INSERT INTO skill_usage_v20
                            (plan_id, tenant_id, task_type, skill_names, feedback_score, success_rate)
                        VALUES ($1,$2,$3,$4,$5,$6)
                        """,
                        [
                            (
                                row.get("plan_id"),
                                row.get("tenant_id", "global"),
                                row.get("task_type", "unknown"),
                                row.get("skill_names", []),
                                row.get("feedback_score", 0.5),
                                row.get("success_rate", 0.5),
                            )
                            for row in skill_batch
                        ],
                    )

            logger.info(
                f"[PlanLearning] flushed: feedback={len(feedback_batch)}, skill_usage={len(skill_batch)}"
            )
        except Exception as exc:
            logger.error(
                f"[PlanLearning] flush error: {exc}, "
                f"queue sizes preserved: feedback={len(self._feedback_queue)}, skill={len(self._skill_usage_queue)}"
            )

    def step_feedback(self, state: Any) -> Any:
        step_count = 0
        if isinstance(state, dict):
            step_count = state.get("step_count", 0)
        elif hasattr(state, "step_count"):
            step_count = state.step_count

        if step_count > 0:
            expected = 0
            if isinstance(state, dict):
                expected = state.get("expected_steps", step_count)
            elif hasattr(state, "expected_steps"):
                expected = state.expected_steps

            efficiency = max(0, 1 - abs(step_count - expected) / max(expected, 1))
            if isinstance(state, dict):
                state["__step_efficiency__"] = efficiency
            else:
                try:
                    setattr(state, "__step_efficiency__", efficiency)
                except Exception:
                    pass
        return state

    async def complete_feedback(
        self,
        state: Any,
        plan_memory_ref: dict[str, Any] | None = None,
        tenant_id: str = "global",
    ) -> None:
        if isinstance(state, dict):
            success = state.get("success", False)
            step_count = state.get("step_count", 0)
            expected_steps = state.get("expected_steps", step_count)
            error_type = state.get("error_type")
            agent_used = state.get("agent_used", "default")
            task_type = state.get("task_type", "unknown")
            skill_names = state.get("skill_names", [])
        else:
            success = getattr(state, "success", False)
            step_count = getattr(state, "step_count", 0)
            expected_steps = getattr(state, "expected_steps", step_count)
            error_type = getattr(state, "error_type", None)
            agent_used = getattr(state, "agent_used", "default")
            task_type = getattr(state, "task_type", "unknown")
            skill_names = getattr(state, "skill_names", [])

        self._feedback_queue.append({
            "plan_id": plan_memory_ref.get("id") if plan_memory_ref else None,
            "tenant_id": tenant_id,
            "success": bool(success),
            "feedback_score": 1.0 if success else 0.0,
            "actual_steps": int(step_count),
            "expected_steps": int(expected_steps),
            "error_type": error_type,
            "agent_used": agent_used,
            "task_type": task_type,
        })

        if skill_names:
            self._skill_usage_queue.append({
                "plan_id": plan_memory_ref.get("id") if plan_memory_ref else None,
                "tenant_id": tenant_id,
                "task_type": task_type,
                "skill_names": list(skill_names),
                "feedback_score": 1.0 if success else 0.0,
                "success_rate": 1.0 if success else 0.0,
            })


class PlanLearningService:
    """PlanLearning 推荐查询服务.

    从 agent_template_v20 / skill_usage_v20 查询历史推荐,
    用于 Step 0 PlanMemory 前置检索命中后的推荐 skills + Agent 配置.
    """

    def __init__(self, pg_pool: Any | None = None) -> None:
        self.pg_pool = pg_pool

    async def recommend_agent_template(
        self, task_type: str, min_success_rate: float = 0.3
    ) -> dict[str, Any] | None:
        if self.pg_pool is None:
            return None
        try:
            async with self.pg_pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    SELECT task_type, agent_slug, system_prompt, middleware_chain,
                           token_budget, success_rate, usage_count, skills
                    FROM agent_template_v20
                    WHERE task_type = $1 AND success_rate >= $2
                    ORDER BY success_rate * LN(usage_count + 1) DESC
                    LIMIT 1
                    """,
                    task_type,
                    min_success_rate,
                )
            if row:
                return dict(row)
        except Exception as exc:
            logger.warning(f"[PlanLearning] recommend_agent_template failed: {exc}")
        return None

    async def recommend_skills(
        self, task_type: str, limit: int = 10, min_usage_count: int = 3
    ) -> list[str]:
        if self.pg_pool is None:
            return []
        try:
            async with self.pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT skill_names, COUNT(*) as cnt, AVG(success_rate) as avg_sr
                    FROM skill_usage_v20
                    WHERE task_type = $1
                    GROUP BY skill_names
                    HAVING COUNT(*) >= $2
                    ORDER BY AVG(success_rate) DESC, COUNT(*) DESC
                    LIMIT $3
                    """,
                    task_type,
                    min_usage_count,
                    limit,
                )
            if rows:
                return list(rows[0]["skill_names"]) if rows[0]["skill_names"] else []
        except Exception as exc:
            logger.warning(f"[PlanLearning] recommend_skills failed: {exc}")
        return []