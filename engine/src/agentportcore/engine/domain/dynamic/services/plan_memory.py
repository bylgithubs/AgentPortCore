from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


def _min_success_rate() -> float:
    try:
        from agentportcore.engine.config.settings import get_settings
        return float(get_settings().plan_memory_min_success_rate)
    except Exception:
        return 0.3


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
    """Facade — 全部转发到 config_loader.plan_memory.PlanMemoryRetriever.

    统一策略 (实施方案第十节):
    旧自研 plan_memory + PlanMemoryRepository 已废弃,
    替换为 PG 原生 Hybrid Search (config_loader.plan_memory.PlanMemoryRetriever).
    本 facade 仅保留旧 API 签名兼容, 核心逻辑全部委托.
    """

    def __init__(self, max_entries: int = 500, **_kwargs: Any) -> None:
        self._retriever: Any = None
        self._bg_tasks: set[Any] = set()
        try:
            from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever

            self._retriever = PlanMemoryRetriever(pg_pool=None, config_loader=None)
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
        if self._retriever is None:
            return

        try:
            embedder = self._get_embedder()
            if embedder is None:
                return
            query_emb = await asyncio.to_thread(embedder, query)
        except Exception:
            return

        complexity = getattr(dag_plan, "complexity_level", "L2") or "L2"
        plan_json = self._serialize_plan(dag_plan)
        try:
            await self._retriever.store(
                user_input=query[:2000],
                embedding=query_emb,
                complexity=complexity,
                success_rate=1.0 if success else 0.0,
                plan_json=plan_json,
            )
        except Exception:
            pass

    @staticmethod
    def _serialize_plan(dag_plan: Any) -> dict[str, Any] | None:
        if dag_plan is None:
            return None
        try:
            nodes: list[dict[str, Any]] = []
            for n in getattr(dag_plan, "nodes", []) or []:
                nodes.append(
                    {
                        "node_id": str(getattr(n, "node_id", "")),
                        "agent_slug": str(getattr(n, "agent_slug", "")),
                        "description": str(getattr(n, "description", "")),
                        "depends_on": list(getattr(n, "depends_on", []) or []),
                        "inherit_from": list(getattr(n, "inherit_from", []) or []),
                    }
                )
            if not nodes:
                return None
            return {
                "nodes": nodes,
                "waves": getattr(dag_plan, "waves", None) or [],
                "plan_type": str(getattr(dag_plan, "plan_type", "dag") or "dag"),
                "complexity_level": str(getattr(dag_plan, "complexity_level", "L2") or "L2"),
            }
        except Exception:
            return None

    async def find_similar(
        self,
        run_query: str,
        *,
        top_k: int = 5,
        retry: int = 1,
        require_success: bool = True,
        **kwargs: Any,
    ) -> list[PlanMemoryEntry]:
        if self._retriever is None:
            return []

        try:
            result = await self._retriever.search(query=run_query, tenant_id="global")
        except Exception:
            return []

        matches = result.get("matches", []) if isinstance(result, dict) else []
        entries: list[PlanMemoryEntry] = []
        for row in matches:
            entry = self._row_to_entry(row)
            if require_success and not entry.success:
                continue
            entries.append(entry)
            if len(entries) >= top_k:
                break
        return entries

    @staticmethod
    def _row_to_entry(row: dict[str, Any]) -> PlanMemoryEntry:
        try:
            import datetime
            created = datetime.datetime.fromisoformat(row.get("created_at", "")) if row.get("created_at") else None
            created_ts = created.timestamp() if created else time.time()
        except Exception:
            created_ts = time.time()
        return PlanMemoryEntry(
            plan_id=str(row.get("id", "")),
            user_query=row.get("user_input", row.get("user_query", "")),
            query_embedding=[],
            dag_plan_json="{}",
            complexity_level=row.get("complexity", row.get("complexity_level", "L2")),
            plan_type="",
            primary_agent="",
            sub_agents=[],
            success=float(row.get("success_rate", 0.5)) > _min_success_rate() if isinstance(row.get("success_rate"), (int, float)) else True,
            total_latency_ms=0.0,
            wave_count=0,
            node_count=0,
            created_at=created_ts,
        )

    def apply_feedback(
        self, plan_id: str, score: float, *, comment: str | None = None
    ) -> bool:
        """同步 fire-and-forget 入口 (兼容旧同步调用方).

        异步上下文中请优先用 apply_feedback_async 以确保反馈信号真正落库.
        """
        if self._retriever is None:
            return False
        try:
            task = asyncio.create_task(
                self._retriever.apply_feedback(
                    plan_id=int(plan_id) if plan_id.isdigit() else 0,
                    success=score > 0.5,
                    score=score,
                    tenant_id="global",
                    comment=comment,
                )
            )
            self._bg_tasks.add(task)

            def _on_done(t: Any) -> None:
                self._bg_tasks.discard(t)
                exc = t.exception()
                if exc is not None:
                    import logging

                    logging.getLogger(__name__).warning(
                        f"[plan_memory] bg apply_feedback failed: {type(exc).__name__}: {exc}"
                    )

            task.add_done_callback(_on_done)
            return True
        except Exception:
            return False

    async def apply_feedback_async(
        self, plan_id: str, score: float, *, comment: str | None = None
    ) -> bool:
        """异步入口: await 到底层 retriever, 确保质量反馈信号真正落库 (质量反馈环闭环)."""
        if self._retriever is None:
            return False
        try:
            return await self._retriever.apply_feedback(
                plan_id=int(plan_id) if plan_id.isdigit() else 0,
                success=score > 0.5,
                score=score,
                tenant_id="global",
                comment=comment,
            )
        except Exception:
            return False

    async def stats(self) -> dict[str, Any]:
        if self._retriever is None:
            return {"total": 0, "backend": "unavailable"}
        try:
            return await self._retriever.stats(tenant_id="global")
        except Exception:
            return {"total": 0, "backend": "error"}

    @staticmethod
    def _get_embedder():
        try:
            from agentportcore.engine.application import deps

            adapter = deps.embeddings
            if adapter is None or not callable(getattr(adapter, "embed_query", None)):
                return None

            def _embed(text: str) -> Any:
                return adapter.embed_query(text)

            return _embed
        except Exception:
            return None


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

    _plan_memory = PlanMemory()
    return _plan_memory
