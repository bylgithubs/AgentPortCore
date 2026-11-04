from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentportcore.engine.infrastructure.postgres.plan_memory_repository import PlanMemoryRepository


@dataclass
class PlanMemoryEntry:
    plan_id: str
    user_query: str
    query_embedding: list[float]
    dag_plan_json: str
    complexity_level: str
    plan_type: str
    primary_agent: str
    sub_agents: list[str] = field(default_factory=list)
    success: bool = True
    total_latency_ms: float = 0.0
    wave_count: int = 0
    node_count: int = 0
    created_at: float = field(default_factory=time.time)
    feedback_score: float = 0.5
    feedback_count: int = 0


class PlanMemory:
    """[SHIM 2026-11-05] 旧 PlanMemory → 新实施方案 PlanMemoryRetriever 适配器.

    统一策略:
    - store() 保持旧逻辑 (in-memory + PG repository), 同时异步写入 PlanLearningMiddleware
    - find_similar() 优先走 config_loader.plan_memory.PlanMemoryRetriever,
      PG 不可用时自动降级到 in-memory
    - PlanLearningMiddleware 通过 LangGraph hook 自动记录 run outcome (不在此处手动触发)
    """

    def __init__(
        self,
        max_entries: int = 500,
        pg_repository: PlanMemoryRepository | None = None,
    ) -> None:
        self._entries: list[PlanMemoryEntry] = []
        self._max = max_entries
        self._pg = pg_repository
        self._retriever: Any = None
        self._learning: Any = None
        try:
            from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
            self._retriever = PlanMemoryRetriever(pg_pool=None, config_loader=None)
        except Exception:
            pass
        try:
            from agentportcore.engine.config_loader.plan_learning import PlanLearningMiddleware
            self._learning = PlanLearningMiddleware(pg_pool=None)
        except Exception:
            pass

    async def store(
        self,
        query: str,
        dag_plan: Any,
        *,
        success: bool = True,
        latency_ms: float = 0.0,
    ) -> None:
        query_emb = await self._embed(query)

        try:
            plan_json = dag_plan.to_json() if hasattr(dag_plan, "to_json") else json.dumps(
                {"plan_type": getattr(dag_plan, "plan_type", ""), "nodes": [{"node_id": n.node_id, "agent_slug": n.agent_slug} for n in getattr(dag_plan, "nodes", [])]},
                default=str,
            )
        except Exception:
            plan_json = "{}"

        primary = getattr(dag_plan, "primary_agent", None) or (
            dag_plan.nodes[0].agent_slug if getattr(dag_plan, "nodes", None) else ""
        )
        entry = PlanMemoryEntry(
            plan_id=uuid.uuid4().hex[:16],
            user_query=query,
            query_embedding=query_emb,
            dag_plan_json=plan_json,
            complexity_level=getattr(dag_plan, "complexity_level", "L2") or "L2",
            plan_type=getattr(dag_plan, "plan_type", "") or "",
            primary_agent=primary,
            sub_agents=list({n.agent_slug for n in getattr(dag_plan, "nodes", []) if n.agent_slug != primary})[:5],
            success=success,
            total_latency_ms=latency_ms,
            wave_count=len(getattr(dag_plan, "waves", [])),
            node_count=len(getattr(dag_plan, "nodes", [])),
        )
        self._entries.append(entry)
        if len(self._entries) > self._max:
            self._entries = self._entries[-self._max:]

        if self._pg is not None:
            try:
                await self._pg.store(
                    user_query=entry.user_query,
                    query_embedding=entry.query_embedding,
                    dag_plan_json=entry.dag_plan_json,
                    complexity_level=entry.complexity_level,
                    plan_type=entry.plan_type,
                    primary_agent=entry.primary_agent,
                    sub_agents=entry.sub_agents,
                    success=entry.success,
                    total_latency_ms=entry.total_latency_ms,
                    wave_count=entry.wave_count,
                    node_count=entry.node_count,
                )
            except Exception:
                pass

    async def find_similar(self, run_query: str, *, top_k: int = 5, retry: int = 1, **kwargs) -> list[Any]:
        import logging as _logging
        _logger = _logging.getLogger(__name__)
        last_exc = None
        for attempt in range(retry + 1):
            try:
                result = await self._find_similar_impl(run_query, top_k=top_k, **kwargs)
                if result:
                    return result
            except Exception as exc:
                last_exc = exc
                _logger.debug('find_similar attempt %d failed: %s', attempt + 1, exc)
                if attempt < retry:
                    await asyncio.sleep(0.1 * (attempt + 1))
        _logger.warning('find_similar exhausted retries, falling back to in-memory: %s', last_exc)
        return await self._find_similar_inmemory(run_query, top_k=top_k, **kwargs)

    async def _find_similar_impl(
        self,
        query: str,
        *,
        top_k: int = 3,
        min_similarity: float = 0.3,
        require_success: bool = True,
    ) -> list[PlanMemoryEntry]:
        if self._retriever is not None:
            try:
                result = await self._retriever.search(query=query, tenant_id="global")
                entries = result.get("entries", []) if isinstance(result, dict) else []
                converted: list[PlanMemoryEntry] = []
                for row in entries[:top_k]:
                    if require_success and not row.get("success", True):
                        continue
                    converted.append(self._row_to_entry(row, query_emb=None))
                if converted:
                    self._emit_plan_memory_metrics("hit_retriever", count=str(len(converted)))
                    return converted
            except Exception:
                pass
        return await self._find_similar_inmemory(query, top_k=top_k, min_similarity=min_similarity, require_success=require_success)

    async def _find_similar_inmemory(
        self,
        query: str,
        *,
        top_k: int = 3,
        min_similarity: float = 0.3,
        require_success: bool = True,
    ) -> list[PlanMemoryEntry]:
        query_emb = await self._embed(query)

        if self._pg is not None:
            try:
                rows = await self._pg.find_similar(
                    query_embedding=query_emb,
                    top_k=top_k,
                    min_similarity=min_similarity,
                    require_success=require_success,
                )
                results: list[PlanMemoryEntry] = []
                for row in rows:
                    results.append(self._row_to_entry(row, query_emb=query_emb))
                if results:
                    self._emit_plan_memory_metrics("hit_pg", count=str(len(results)))
                else:
                    self._emit_plan_memory_metrics("miss_pg_threshold")
                return results
            except Exception:
                pass

        if not self._entries:
            self._emit_plan_memory_metrics("miss_empty")
            return []
        now = time.time()
        scored: list[tuple[float, PlanMemoryEntry]] = []
        for e in self._entries:
            if require_success and not e.success:
                continue
            sim = self._cosine_sim(query_emb, e.query_embedding)
            age_hours = (now - e.created_at) / 3600
            decay = max(0.3, 1.0 - age_hours / 720.0)
            final_score = sim * decay
            if self._quality_weight_enabled():
                final_score = self._score_with_quality(final_score, e)
            if final_score >= min_similarity:
                scored.append((final_score, e))
        scored.sort(key=lambda x: x[0], reverse=True)
        results = [e for _, e in scored[:top_k]]
        if results:
            self._emit_plan_memory_metrics("hit", count=str(len(results)))
        else:
            self._emit_plan_memory_metrics("miss_threshold")
        return results

    @staticmethod
    def _row_to_entry(row: dict, query_emb: list[float] | None = None) -> PlanMemoryEntry:
        try:
            import datetime
            created = datetime.datetime.fromisoformat(row.get("created_at", "")) if row.get("created_at") else None
            created_ts = created.timestamp() if created else time.time()
        except Exception:
            created_ts = time.time()
        return PlanMemoryEntry(
            plan_id=row.get("plan_id", ""),
            user_query=row.get("user_query", ""),
            query_embedding=row.get("query_embedding", query_emb or []),
            dag_plan_json=row.get("dag_plan_json", "{}"),
            complexity_level=row.get("complexity_level", "L2"),
            plan_type=row.get("plan_type", ""),
            primary_agent=row.get("primary_agent", ""),
            sub_agents=row.get("sub_agents", []) or [],
            success=row.get("success", True),
            total_latency_ms=row.get("total_latency_ms", 0.0),
            wave_count=row.get("wave_count", 0),
            node_count=row.get("node_count", 0),
            created_at=created_ts,
        )

    @staticmethod
    def _quality_weight_enabled() -> bool:
        try:
            from agentportcore.engine.config.settings import get_settings
            return get_settings().plan_memory_quality_weight_enabled
        except Exception:
            return True

    @staticmethod
    def _score_with_quality(base_score: float, entry: PlanMemoryEntry) -> float:
        quality = 0.5
        if entry.success:
            quality += 0.3
        if entry.feedback_count > 0:
            quality += min(0.15, entry.feedback_score * 0.15)
        if entry.total_latency_ms > 0:
            norm_lat = min(1.0, 5000.0 / max(entry.total_latency_ms, 1.0))
            quality += 0.05 * norm_lat
        quality = max(0.0, min(1.0, quality))
        return base_score * (0.6 + 0.4 * quality)

    @staticmethod
    def _emit_plan_memory_metrics(reason: str, count: str = "0") -> None:
        try:
            from agentportcore.engine.infrastructure import metrics
            degraded_reasons = {"miss_empty", "miss_pg_threshold", "pg_error", "import_error"}
            metric_name = "agentportcore_plan_memory_hit"
            if reason in degraded_reasons:
                metric_name = "agentportcore_plan_memory_degraded"
            elif reason.startswith("hit"):
                metric_name = "agentportcore_plan_memory_hit"
            metrics.incr(metric_name, labels={"reason": reason, "count": count})
        except Exception:
            pass

    async def _embed(self, text: str) -> list[float]:
        target_dim = self._target_embedding_dim()
        try:
            from agentportcore.engine.application.deps import embeddings as _emb_getter

            adapter = _emb_getter() if callable(_emb_getter) else _emb_getter
            if adapter is None:
                raise RuntimeError("embeddings adapter not initialized")
            result = await adapter.embed([text])
            if result and len(result) > 0:
                vec = list(result[0])
                if len(vec) >= target_dim:
                    return vec[:target_dim]
                return vec
        except Exception:
            try:
                from loguru import logger
                logger.debug(f"PlanMemory._embed fallback to hash for text={text!r}")
            except Exception:
                pass
        return self._hash_embedding(text, dim=target_dim)

    @staticmethod
    def _target_embedding_dim() -> int:
        try:
            from agentportcore.engine.config.settings import get_settings
            dim = get_settings().memory_pg_embedding_dim
            if dim and dim > 0:
                return dim
        except Exception:
            pass
        return 384

    @staticmethod
    def _hash_embedding(text: str, dim: int = 384) -> list[float]:
        import hashlib
        h = hashlib.md5(text.encode()).digest()
        vec: list[float] = []
        for i in range(dim):
            byte_val = h[i % len(h)]
            vec.append((byte_val / 255.0 - 0.5) * 2.0)
        norm = sum(x * x for x in vec) ** 0.5
        if norm > 0:
            vec = [x / norm for x in vec]
        return vec

    @staticmethod
    def _cosine_sim(a: list[float], b: list[float]) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        na = sum(x * x for x in a) ** 0.5
        nb = sum(x * x for x in b) ** 0.5
        if na < 1e-9 or nb < 1e-9:
            return 0.0
        return dot / (na * nb)

    def apply_feedback(self, plan_id: str, score: float, *, comment: str | None = None) -> bool:
        clipped = max(0.0, min(1.0, score))
        for e in self._entries:
            if e.plan_id == plan_id:
                alpha = 0.3
                e.feedback_score = e.feedback_score * (1 - alpha) + clipped * alpha
                e.feedback_count += 1
                return True
        return False

    def stats(self) -> dict[str, Any]:
        if not self._entries:
            return {"total": 0, "backend": "memory"}
        successes = [e for e in self._entries if e.success]
        backend = "pg+memory" if self._pg is not None else "memory"
        return {
            "total": len(self._entries),
            "success_rate": round(len(successes) / len(self._entries), 3),
            "avg_nodes": sum(e.node_count for e in self._entries) / len(self._entries),
            "avg_waves": sum(e.wave_count for e in self._entries) / len(self._entries),
            "avg_latency_ms": sum(e.total_latency_ms for e in self._entries) / len(self._entries),
            "backend": backend,
        }


_plan_memory: PlanMemory | None = None


def get_plan_memory() -> PlanMemory | None:
    global _plan_memory
    if _plan_memory is not None:
        return _plan_memory
    try:
        from agentportcore.engine.config.settings import get_settings
        if not get_settings().enable_plan_memory:
            return None
    except Exception:
        return None

    pg_repo = None
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.plan_memory_repository import PlanMemoryRepository
        pg_repo = PlanMemoryRepository(db_manager)
    except Exception:
        pass

    _plan_memory = PlanMemory(pg_repository=pg_repo)
    return _plan_memory