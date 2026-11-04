from __future__ import annotations

from typing import Any


class PlanMemorySearch:
    """[SHIM 2026-11-05] 旧 PlanMemorySearch → 新 config_loader.plan_memory.PlanMemoryRetriever 适配器.

    hybrid_search() 转发到 PlanMemoryRetriever.retrieve().
    """

    def __init__(
        self,
        pg_pool: Any | None = None,
        hybrid_config: dict[str, Any] | None = None,
    ) -> None:
        self._pg_pool = pg_pool
        self._cfg = hybrid_config
        self._retriever: Any = None
        try:
            from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
            self._retriever = PlanMemoryRetriever(pg_pool=pg_pool, config_loader=None)
        except Exception:
            pass

    async def hybrid_search(
        self,
        query: str,
        query_embedding: list[float] | None = None,
        complexity: str | None = None,
        tenant_id: str = "global",
    ) -> list[dict[str, Any]]:
        if self._retriever is not None:
            try:
                results = await self._retriever.retrieve(
                    query=query,
                    query_embedding=query_embedding,
                    tenant_id=tenant_id,
                    complexity=complexity,
                )
                if results:
                    return results
            except Exception:
                pass
        return []