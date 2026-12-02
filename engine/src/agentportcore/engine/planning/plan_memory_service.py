from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


def _load_plan_memory_config() -> dict[str, Any]:
    """从 PG unified_runtime_config.plan_memory 加载配置, 失败回退默认值."""
    cfg: dict[str, Any] = {
        "enabled": True,
        "reuse_threshold": 0.85,
        "candidate_limit": 50,
        "min_similarity": 0.85,
        "top_k": 50,
        "embedding_cache": {"enabled": True, "ttl_seconds": 3600.0},
    }
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT config_value FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'plan_memory'"
                )
                row = cur.fetchone()
                if row and row[0]:
                    for key, value in row[0].items():
                        if key == "candidate_limit" and isinstance(value, int):
                            cfg["top_k"] = value
                        elif isinstance(value, dict):
                            cfg[key] = value
                        else:
                            cfg[key] = value
                emb_cache = cfg.get("embedding_cache", {})
                if isinstance(emb_cache, dict):
                    ttl = emb_cache.get("ttl_seconds")
                    if isinstance(ttl, (int, float)):
                        cfg["embedding_cache_ttl"] = float(ttl)
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


class PlanMemoryService:
    """PlanMemoryService — 检索器薄封装 (实施方案5.2/5.4).

    职责:
      - search: 嵌入缓存 + 阈值过滤 + 推荐字段聚合
      - write_feedback: 复用 PlanLearningMiddleware._complete_feedback (不重复造轮子)
      - collect_plan_execution_deviation: 规划-执行偏差收集 (喂回 plan_feedback)

    不重复:
      - 不实现嵌入 (复用 embedder)
      - 不实现反馈落库 (复用 PlanLearningMiddleware)
      - 不实现 PG 查询 (复用 PlanMemoryRetriever)
    """

    EMBED_CACHE_TTL = 3600.0
    DEVIATION_MAX_DIFF = 50
    REDIS_CACHE_PREFIX = "pm:embed:"

    def __init__(
        self,
        retriever: Any,
        plan_learning: Any | None = None,
        embedder: Callable[[str], Any] | None = None,
        min_similarity: float = 0.85,
        top_k: int = 50,
        redis_client: Any | None = None,
    ) -> None:
        self.retriever = retriever
        self.plan_learning = plan_learning
        self.embedder = embedder
        self.min_similarity = min_similarity
        self.top_k = top_k
        self._embed_cache: dict[str, tuple[Any, float]] = {}
        self._redis = redis_client

    @classmethod
    def from_config(
        cls,
        retriever: Any,
        plan_learning: Any | None = None,
        embedder: Callable[[str], Any] | None = None,
        redis_client: Any | None = None,
    ) -> PlanMemoryService:
        """从 PG unified_runtime_config.plan_memory 加载配置创建实例.

        配置加载失败时回退到默认值 (min_similarity=0.85, top_k=50).
        """
        cfg = _load_plan_memory_config()
        return cls(
            retriever=retriever,
            plan_learning=plan_learning,
            embedder=embedder,
            min_similarity=cfg.get("min_similarity", 0.85),
            top_k=cfg.get("top_k", 50),
            redis_client=redis_client,
        )

    async def search(
        self,
        query: str,
        tenant_id: str = "global",
        complexity: str | None = None,
    ) -> dict[str, Any]:
        """检索入口 — 嵌入缓存 + 阈值过滤.

        Returns:
            {
                "plan_memory": list[dict] | None,   # 命中的相似历史计划
                "recommended_skills": list[str] | None,
                "recommended_agent_template": dict | None,
                "success_rate_avg": float,
                "similarity_scores": list[float],
            }
        """
        if not query or not query.strip():
            return {
                "plan_memory": None,
                "recommended_skills": None,
                "recommended_agent_template": None,
                "success_rate_avg": 0.0,
                "similarity_scores": [],
            }

        cache_key = hashlib.md5(query.encode("utf-8")).hexdigest()
        embedding = self._embed_cache_get(cache_key)
        if embedding is None and self.embedder is not None:
            try:
                embedding = await self._safe_embed(query)
                if embedding is not None:
                    self._embed_cache_set(cache_key, embedding)
            except Exception as exc:
                logger.debug(f"[PlanMemoryService] embed failed: {exc}")

        try:
            if embedding is not None:
                result = await self.retriever.retrieve(
                    query=query,
                    query_embedding=embedding,
                    tenant_id=tenant_id,
                    complexity=complexity,
                )
                result = {"plans": result} if isinstance(result, list) else result
            else:
                result = await self.retriever.search(
                    query=query,
                    tenant_id=tenant_id,
                    complexity=complexity,
                )
        except Exception as exc:
            logger.warning(f"[PlanMemoryService] retriever.search failed: {exc}")
            result = {}

        plans = result.get("plans") or result.get("plan_memory") or []
        filtered = []
        scores: list[float] = []
        for p in plans:
            sim = float(
                p.get("similarity")
                or p.get("score")
                or p.get("final_score")
                or p.get("rrf_score")
                or 0.0
            )
            if sim >= self.min_similarity:
                filtered.append(p)
                scores.append(sim)
        filtered = filtered[: self.top_k]
        scores = scores[: self.top_k]

        success_rates = [
            float(p.get("success_rate", 0.0) or 0.0)
            for p in filtered
            if p.get("success_rate") is not None
        ]
        success_rate_avg = (
            sum(success_rates) / len(success_rates) if success_rates else 0.0
        )

        recommended_skills = result.get("recommended_skills")
        recommended_agent_template = result.get("recommended_agent_template")
        if recommended_skills is None and self.plan_learning is not None:
            try:
                task_type = self._infer_task_type(query, complexity)
                recommended_skills = await self.plan_learning.recommend_skills(task_type)
            except Exception:
                recommended_skills = None
        if recommended_agent_template is None and self.plan_learning is not None:
            try:
                task_type = self._infer_task_type(query, complexity)
                recommended_agent_template = await self.plan_learning.recommend_agent_template(task_type)
            except Exception:
                recommended_agent_template = None

        return {
            "plan_memory": filtered or None,
            "recommended_skills": recommended_skills,
            "recommended_agent_template": recommended_agent_template,
            "success_rate_avg": round(success_rate_avg, 4),
            "similarity_scores": [round(s, 4) for s in scores],
        }

    async def write_feedback(
        self,
        plan_id: str | None,
        success: bool,
        actual_steps: int = 0,
        expected_steps: int = 0,
        error_type: str | None = None,
        agent_used: str = "default",
        task_type: str = "unknown",
    ) -> None:
        """写入反馈 — 委托给 PlanLearningMiddleware._complete_feedback."""
        if self.plan_learning is None:
            logger.debug("[PlanMemoryService] write_feedback skipped: no plan_learning")
            return
        state = {
            "success": success,
            "step_count": actual_steps,
            "expected_steps": expected_steps or actual_steps,
            "error_type": error_type,
            "agent_used": agent_used,
            "task_type": task_type,
        }
        plan_memory_ref = {"id": plan_id} if plan_id else None
        try:
            await self.plan_learning._complete_feedback(state, plan_memory_ref)
        except Exception as exc:
            logger.warning(f"[PlanMemoryService] write_feedback failed: {exc}")

    @staticmethod
    def collect_plan_execution_deviation(
        plan: dict[str, Any],
        executed_tasks: list[str],
    ) -> dict[str, Any]:
        """规划-执行偏差收集.

        Args:
            plan: TaskPlan.model_dump() 格式 {"tasks": [...], ...}
            executed_tasks: 实际执行完成的 task_id 列表

        Returns:
            {
                "expected_task_count": int,
                "executed_task_count": int,
                "skipped_tasks": list[str],
                "extra_tasks": list[str],
                "completion_rate": float,
            }
        """
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        expected_ids = {
            t.get("task_id") for t in tasks if isinstance(t, dict) and t.get("task_id")
        }
        executed_set = set(executed_tasks or [])

        skipped = sorted(expected_ids - executed_set)
        extra = sorted(executed_set - expected_ids)

        expected_count = len(expected_ids)
        executed_count = len(executed_set & expected_ids)
        completion_rate = (
            executed_count / expected_count if expected_count > 0 else 0.0
        )

        return {
            "expected_task_count": expected_count,
            "executed_task_count": executed_count,
            "skipped_tasks": skipped[: PlanMemoryService.DEVIATION_MAX_DIFF],
            "extra_tasks": extra[: PlanMemoryService.DEVIATION_MAX_DIFF],
            "completion_rate": round(completion_rate, 4),
        }

    async def _safe_embed(self, text: str) -> Any:
        if self.embedder is None:
            return None
        result = self.embedder(text)
        if hasattr(result, "__await__"):
            result = await result
        return result

    def _embed_cache_get(self, key: str) -> Any | None:
        entry = self._embed_cache.get(key)
        if entry is not None:
            value, expire_at = entry
            if expire_at >= time.monotonic():
                return value
            self._embed_cache.pop(key, None)

        if self._redis is not None:
            try:
                import json as _json
                raw = self._redis.get(f"{self.REDIS_CACHE_PREFIX}{key}")
                if raw is not None:
                    data = _json.loads(raw) if isinstance(raw, (bytes, str)) else raw
                    return data.get("v")
            except Exception:
                pass
        return None

    def _embed_cache_set(self, key: str, value: Any) -> None:
        self._embed_cache[key] = (value, time.monotonic() + self.EMBED_CACHE_TTL)
        if self._redis is not None:
            try:
                import json as _json
                payload = _json.dumps({"v": value})
                self._redis.setex(
                    f"{self.REDIS_CACHE_PREFIX}{key}",
                    int(self.EMBED_CACHE_TTL),
                    payload,
                )
            except Exception:
                pass

    @staticmethod
    def _infer_task_type(query: str, complexity: str | None) -> str:
        q = (query or "").lower()
        if any(k in q for k in ("写", "代码", "code", "实现", "开发")):
            return "coding"
        if any(k in q for k in ("分析", "分析", "分析", "研究", "research")):
            return "analysis"
        if complexity in ("L3", "L4"):
            return "complex"
        return "general"
