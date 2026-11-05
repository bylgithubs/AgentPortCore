"""Phase 27: ReflectionDatabase — RunExperienceStore + WaveExecutionStore + PlanMemory 三层统一存储.

与已有模块的关系:
  - Phase 5 PlanMemory (plan_memory.py) → 本类 wrap 为第三层 PlanMemoryStore, 追加 pattern 索引
  - Phase 18 SelfReflection (self_reflection.py) → WaveReflection 结果自动写入 WaveExecutionStore
  - Phase 11/18 unified_orchestrator → Run 级完整经验写入 RunExperienceStore

三层存储设计:
  Layer 1: RunExperienceStore — Run 全量经验 (输入/Plan/执行/结果/反思, ~KB/Run)
  Layer 2: WaveExecutionStore — Wave 粒度执行历史 (节点状态/延迟/元认知信号, ~百B/Wave)
  Layer 3: PlanMemoryStore — 成功 Plan 模板库 + 向量 pattern 索引 (PlanMemory 已有, 追加检索)

存储后端: 三层统一使用 asyncpg + in-memory fallback, 生产可切 pgvector / Redis 混合.

Settings:
  enable_reflection_database=False (默认)
  reflection_run_experience_enabled=False
  reflection_wave_execution_enabled=False
  reflection_plan_memory_enabled=False
  reflection_vector_backend=pgvector  # pgvector | faiss | off
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemory


@dataclass
class RunExperience:
    """Phase 27 Layer 1: Run 全量经验 — 输入/Plan/执行/结果/反思."""
    run_id: str
    user_query: str
    complexity_level: str = "L2"
    initial_plan_json: str = "{}"
    final_plan_json: str = "{}"
    plan_adaptations: list[dict[str, Any]] = field(default_factory=list)
    replan_rounds: list[dict[str, Any]] = field(default_factory=list)
    wave_results: list[dict[str, Any]] = field(default_factory=list)
    reflection_snapshots: list[dict[str, Any]] = field(default_factory=list)
    blackboard_snapshot_keys: list[str] = field(default_factory=list)
    success: bool = False
    total_latency_ms: float = 0.0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    agent_usage: dict[str, int] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)


@dataclass
class WaveExecutionRecord:
    """Phase 27 Layer 2: Wave 粒度执行历史."""
    run_id: str
    wave_index: int
    iteration: int
    node_results: list[dict[str, Any]] = field(default_factory=list)
    meta_cognition_signal: dict[str, Any] | None = None
    reflection_summary: str = ""
    blackboard_delta_keys: list[str] = field(default_factory=list)
    completed_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    latency_ms: float = 0.0
    created_at: float = field(default_factory=time.time)


class _BaseInMemoryStore:
    """Phase 27 三层存储的统一 in-memory 基座."""

    def __init__(self, max_entries: int = 10_000) -> None:
        self._data: dict[str, Any] = {}
        self._max = max_entries
        self._order: list[str] = []

    def _evict_if_needed(self) -> None:
        while len(self._order) > self._max:
            oldest = self._order.pop(0)
            self._data.pop(oldest, None)


class RunExperienceStore(_BaseInMemoryStore):
    """Phase 27 Layer 1: Run 完整经验存储."""

    async def save(self, exp: RunExperience) -> None:
        self._data[exp.run_id] = exp
        if exp.run_id in self._order:
            self._order.remove(exp.run_id)
        self._order.append(exp.run_id)
        self._evict_if_needed()
        logger.debug(f"Phase 27 RunExperienceStore: saved run_id={exp.run_id}, success={exp.success}")

    async def get(self, run_id: str) -> RunExperience | None:
        return self._data.get(run_id)

    async def query_by_query_text(self, query_text: str, *, limit: int = 10) -> list[RunExperience]:
        text = query_text.lower()
        results = [exp for exp in reversed(self._order) if text in self._data[exp].user_query.lower()]
        return [self._data[rid] for rid in results[:limit]]

    async def query_by_complexity(self, complexity_level: str, *, limit: int = 20) -> list[RunExperience]:
        results = [rid for rid in reversed(self._order) if self._data[rid].complexity_level == complexity_level]
        return [self._data[rid] for rid in results[:limit]]


class WaveExecutionStore(_BaseInMemoryStore):
    """Phase 27 Layer 2: Wave 粒度执行历史."""

    async def save(self, record: WaveExecutionRecord) -> None:
        key = f"{record.run_id}::wave{record.wave_index}::iter{record.iteration}"
        self._data[key] = record
        if key in self._order:
            self._order.remove(key)
        self._order.append(key)
        self._evict_if_needed()

    async def get_by_run(self, run_id: str) -> list[WaveExecutionRecord]:
        return [self._data[k] for k in self._order if k.startswith(f"{run_id}::")]

    async def get_by_wave(self, run_id: str, wave_index: int) -> list[WaveExecutionRecord]:
        prefix = f"{run_id}::wave{wave_index}::"
        return [self._data[k] for k in self._order if k.startswith(prefix)]


class ReflectionDatabase:
    """Phase 27: RunExperienceStore + WaveExecutionStore + PlanMemoryStore 三层统一入口.

    统一封装、统一开关、统一检索接口. 业务层只需与本类交互.

    用法:
        db = ReflectionDatabase(plan_memory=plan_memory_instance)
        await db.record_run_start(run_id=..., user_query=..., ...)
        await db.record_wave_execution(run_id=..., wave_index=..., ...)
        await db.record_run_end(run_id=..., success=..., ...)
        similar_plans = await db.find_similar_plans("用户的查询")
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        run_store_enabled: bool = False,
        wave_store_enabled: bool = False,
        plan_memory_store_enabled: bool = False,
        vector_backend: str = "pgvector",
        plan_memory: PlanMemory | None = None,
    ) -> None:
        self.enabled = enabled
        self.run_store_enabled = run_store_enabled
        self.wave_store_enabled = wave_store_enabled
        self.plan_memory_store_enabled = plan_memory_store_enabled
        self.vector_backend = vector_backend
        self.run_store = RunExperienceStore() if run_store_enabled else None
        self.wave_store = WaveExecutionStore() if wave_store_enabled else None
        self._plan_memory = plan_memory
        self._run_experiences: dict[str, RunExperience] = {}
        self._pg_pool: Any = None
        self._pg_backend_available: bool = False
        self._try_init_pg_backend()

    def _try_init_pg_backend(self) -> None:
        """Phase 27: 自动检测 asyncpg + DATABASE_URL → PostgreSQL pgvector 持久化."""
        if self.vector_backend == "off":
            return
        if not self.enabled:
            return
        try:
            import os
            self._pg_db_url = (
                os.environ.get("AGENTPORTCORE_DATABASE_URL")
                or os.environ.get("DATABASE_URL", "")
                or os.environ.get("AGENTPORTCORE_DB_URL", "")
            ).replace("postgresql+asyncpg://", "postgresql://")
            if not self._pg_db_url:
                logger.debug("ReflectionDatabase PG backend skipped: no DATABASE_URL configured (using in-memory)")
                return
            import asyncpg
            self._pg_backend_available = True
            self._pg_connect_lock: Any | None = None
            logger.info("Phase 27 ReflectionDatabase PG backend detected (will connect on first write)")
        except ImportError:
            logger.debug("ReflectionDatabase PG backend skipped: asyncpg not installed (using in-memory)")
        except Exception as exc:
            logger.debug("ReflectionDatabase PG backend init failed: %s (fallback in-memory)", exc)

    async def _ensure_pg_conn(self) -> Any | None:
        """Lazy init asyncpg connection on first write."""
        if not self._pg_backend_available or not getattr(self, "_pg_db_url", ""):
            return None
        if self._pg_pool is not None:
            return self._pg_pool
        try:
            from agentportcore.engine.infrastructure.postgres.connection import asyncpg_connect
            self._pg_pool = await asyncpg_connect(self._pg_db_url)
            return self._pg_pool
        except Exception as exc:
            logger.debug("ReflectionDatabase PG connect failed: %s", exc)
            self._pg_backend_available = False
            return None

    async def _pg_write_run_experience(self, exp: "RunExperience") -> None:
        """Fire-and-forget write RunExperience to PG (pgvector embedding + JSON payload)."""
        conn = await self._ensure_pg_conn()
        if conn is None:
            return
        _embedding_vec: str | None = None
        if self.vector_backend != "off":
            try:
                from agentportcore.engine.infrastructure.embeddings.service import get_embeddings
                texts = [exp.user_query]
                emb = await get_embeddings(texts, use_cache=True)
                if emb and emb[0]:
                    _embedding_vec = f"[{','.join(str(round(v, 6)) for v in emb[0])}]"
            except Exception as exc:
                logger.debug("ReflectionDatabase embedding generation skipped: %s", exc)
        try:
            await conn.execute(
                """INSERT INTO agentportcore.reflection_run_experience
                   (run_id, user_query, complexity_level, initial_plan_json, success,
                    final_plan_json, total_latency_ms, embedding)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,CASE WHEN $8 IS NOT NULL THEN $8::vector ELSE NULL END)
                   ON CONFLICT (run_id) DO UPDATE SET
                     success=EXCLUDED.success, final_plan_json=EXCLUDED.final_plan_json,
                     total_latency_ms=EXCLUDED.total_latency_ms,
                     embedding=CASE WHEN EXCLUDED.embedding IS NOT NULL THEN EXCLUDED.embedding ELSE reflection_run_experience.embedding END""",
                exp.run_id, exp.user_query, exp.complexity_level,
                self._safe_json(exp.initial_plan_json), exp.success,
                self._safe_json(exp.final_plan_json),
                exp.total_latency_ms, _embedding_vec,
            )
        except Exception as exc:
            logger.debug("ReflectionDatabase PG write run_experience failed: %s", exc)

    async def _pg_write_wave_execution(self, rec: "WaveExecutionRecord") -> None:
        conn = await self._ensure_pg_conn()
        if conn is None:
            return
        try:
            import time as _t
            _wave_id = f"{rec.run_id}_w{rec.wave_index}_{rec.iteration}"
            _success = rec.failed_count == 0
            _node_statuses = self._safe_json(rec.node_results)
            await conn.execute(
                """INSERT INTO agentportcore.reflection_wave_execution
                   (wave_id, run_id, wave_index, iteration, node_statuses,
                    avg_latency_ms, success, started_at, completed_at)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                   ON CONFLICT (wave_id) DO UPDATE SET
                     node_statuses=EXCLUDED.node_statuses,
                     avg_latency_ms=EXCLUDED.avg_latency_ms,
                     success=EXCLUDED.success,
                     completed_at=EXCLUDED.completed_at""",
                _wave_id, rec.run_id, rec.wave_index, rec.iteration,
                _node_statuses, rec.latency_ms, _success,
                rec.started_at if hasattr(rec, 'started_at') else _t.time(),
                rec.completed_at if hasattr(rec, 'completed_at') else _t.time(),
            )
        except Exception as exc:
            logger.warning("ReflectionDatabase PG write wave_execution failed: %s", exc)

    # ── Run 级写入 ──────────────────────────────────────────────

    async def record_run_start(
        self,
        *,
        run_id: str,
        user_query: str,
        complexity_level: str = "L2",
        initial_plan: Any | None = None,
    ) -> RunExperience:
        exp = self._run_experiences.get(run_id)
        if exp is None:
            exp = RunExperience(
                run_id=run_id,
                user_query=user_query,
                complexity_level=complexity_level,
                initial_plan_json=self._safe_json(initial_plan),
            )
            self._run_experiences[run_id] = exp
        if self._pg_backend_available:
            import asyncio as _asyncio
            try:
                _asyncio.ensure_future(self._pg_write_run_experience(exp))
            except Exception:
                pass
        return exp

    async def record_plan_adaptation(
        self,
        run_id: str,
        adaptation: dict[str, Any],
    ) -> None:
        exp = self._run_experiences.get(run_id)
        if exp is None:
            return
        exp.plan_adaptations.append(adaptation)

    async def record_replan_round(
        self,
        run_id: str,
        replan_info: dict[str, Any],
    ) -> None:
        exp = self._run_experiences.get(run_id)
        if exp is None:
            return
        exp.replan_rounds.append(replan_info)

    async def record_run_end(
        self,
        run_id: str,
        *,
        success: bool,
        final_plan: Any | None = None,
        total_latency_ms: float = 0.0,
        total_tokens: int = 0,
        total_cost_usd: float = 0.0,
        agent_usage: dict[str, int] | None = None,
    ) -> None:
        exp = self._run_experiences.pop(run_id, None)
        if exp is None or not self.enabled:
            return
        exp.success = success
        exp.final_plan_json = self._safe_json(final_plan)
        exp.total_latency_ms = total_latency_ms
        exp.total_tokens = total_tokens
        exp.total_cost_usd = total_cost_usd
        exp.agent_usage = agent_usage or {}

        if self._pg_backend_available:
            import asyncio as _asyncio
            try:
                _asyncio.ensure_future(self._pg_write_run_experience(exp))
            except Exception:
                pass

        if self.run_store_enabled and self.run_store:
            await self.run_store.save(exp)

        if self.plan_memory_store_enabled and self._plan_memory and success and final_plan is not None:
            try:
                await self._plan_memory.store(
                    query=exp.user_query,
                    dag_plan=final_plan,
                    success=True,
                    latency_ms=total_latency_ms,
                )
            except Exception as exc:
                logger.debug(f"Phase 27 ReflectionDatabase → PlanMemory 写入跳过: {exc}")

    # ── Wave 级写入 ──────────────────────────────────────────────

    async def record_wave_execution(
        self,
        *,
        run_id: str,
        wave_index: int,
        iteration: int,
        node_results: list[dict[str, Any]],
        meta_cognition_signal: dict[str, Any] | None = None,
        reflection_summary: str = "",
        completed_count: int = 0,
        failed_count: int = 0,
        skipped_count: int = 0,
        latency_ms: float = 0.0,
    ) -> None:
        exp = self._run_experiences.get(run_id)
        record = WaveExecutionRecord(
            run_id=run_id,
            wave_index=wave_index,
            iteration=iteration,
            node_results=node_results,
            meta_cognition_signal=meta_cognition_signal,
            reflection_summary=reflection_summary,
            completed_count=completed_count,
            failed_count=failed_count,
            skipped_count=skipped_count,
            latency_ms=latency_ms,
        )

        if exp is not None:
            exp.wave_results.append({
                "wave_index": wave_index,
                "iteration": iteration,
                "completed": completed_count,
                "failed": failed_count,
                "latency_ms": latency_ms,
            })

        if self.wave_store_enabled and self.wave_store:
            await self.wave_store.save(record)

        if self._pg_backend_available:
            import asyncio as _asyncio
            try:
                _asyncio.ensure_future(self._pg_write_wave_execution(record))
            except Exception:
                pass

    # ── 检索接口 ──────────────────────────────────────────────

    async def find_similar_plans(
        self,
        query_text: str,
        *,
        top_k: int = 5,
        min_similarity: float = 0.6,
    ) -> list[dict[str, Any]]:
        """Phase 27: 从 PlanMemory 检索相似历史 Plan."""
        if self._plan_memory is None:
            return []
        try:
            results = await self._plan_memory.search(query_text, top_k=top_k, min_similarity=min_similarity)
            return results
        except Exception as exc:
            logger.debug(f"Phase 27 ReflectionDatabase find_similar_plans 跳过: {exc}")
            return []

    async def get_run_experience(self, run_id: str) -> RunExperience | None:
        if self.run_store and self.run_store_enabled:
            return await self.run_store.get(run_id)
        return None

    async def get_wave_records(self, run_id: str) -> list[WaveExecutionRecord]:
        if self.wave_store and self.wave_store_enabled:
            return await self.wave_store.get_by_run(run_id)
        return []

    # ── 内部工具 ──────────────────────────────────────────────

    @staticmethod
    def _safe_json(obj: Any) -> str:
        if obj is None:
            return "{}"
        try:
            if hasattr(obj, "to_json"):
                return obj.to_json()
            return json.dumps(obj, default=str, ensure_ascii=False)
        except Exception:
            return "{}"