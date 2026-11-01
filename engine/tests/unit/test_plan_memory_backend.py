from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agentportcore.engine.domain.dynamic.services.plan_memory import (
    PlanMemory,
    PlanMemoryEntry,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan


def _make_plan(nodes: list[tuple[str, str]] | None = None) -> DagPlan:
    nodes = nodes or [("n1", "agent-a"), ("n2", "agent-b")]
    dag_nodes = [
        DagNode(
            node_id=nid,
            agent_slug=slug,
            description=f"task-{nid}",
            depends_on=[nodes[i - 1][0]] if i > 0 else [],
        )
        for i, (nid, slug) in enumerate(nodes)
    ]
    waves = [[n[0]] for n in nodes]
    return DagPlan(
        plan_type="dag",
        nodes=dag_nodes,
        waves=waves,
        complexity_level="L2",
    )


class TestPlanMemoryBackendFallback:
    @pytest.mark.asyncio
    async def test_memory_backend_when_no_pg_repo(self):
        pm = PlanMemory(pg_repository=None)
        plan = _make_plan()
        await pm.store("hello world", plan, success=True, latency_ms=123.0)

        stats = pm.stats()
        assert stats["total"] == 1
        assert stats["backend"] == "memory"

    @pytest.mark.asyncio
    async def test_pg_backend_when_repo_works(self):
        fake_repo = MagicMock()
        fake_repo.store = AsyncMock()
        fake_repo.find_similar = AsyncMock(return_value=[])
        fake_repo.health_check = AsyncMock(return_value=True)

        pm = PlanMemory(pg_repository=fake_repo)
        plan = _make_plan()
        await pm.store("pg query", plan, success=True)

        fake_repo.store.assert_awaited_once()
        stats = pm.stats()
        assert stats["backend"] in ("pg+memory", "pgvector")

    @pytest.mark.asyncio
    async def test_fallback_to_memory_when_pg_store_fails(self):
        fake_repo = MagicMock()
        fake_repo.store = AsyncMock(side_effect=RuntimeError("pg down"))

        pm = PlanMemory(pg_repository=fake_repo)
        plan = _make_plan()
        await pm.store("fallback test", plan, success=True)

        stats = pm.stats()
        assert stats["total"] == 1
        assert stats["backend"] == "pg+memory"

        results = await pm.find_similar("fallback test", top_k=1)
        assert len(results) == 1
        assert results[0].user_query == "fallback test"

    @pytest.mark.asyncio
    async def test_fallback_to_memory_when_pg_find_fails(self):
        fake_repo = MagicMock()
        fake_repo.store = AsyncMock()
        fake_repo.find_similar = AsyncMock(side_effect=RuntimeError("pg down"))

        pm = PlanMemory(pg_repository=fake_repo)
        plan = _make_plan()
        await pm.store("q1", plan, success=True)

        results = await pm.find_similar("q1", top_k=3)
        assert len(results) >= 1
        assert results[0].user_query == "q1"

    @pytest.mark.asyncio
    async def test_store_evicts_oldest_when_max_reached(self):
        pm = PlanMemory(max_entries=3, pg_repository=None)
        plans = [_make_plan() for _ in range(5)]
        for i in range(5):
            await pm.store(f"query-{i}", plans[i], success=True)

        stats = pm.stats()
        assert stats["total"] == 3

        latest = await pm.find_similar("query-4", top_k=5)
        queries = {e.user_query for e in latest}
        assert "query-0" not in queries
        assert "query-4" in queries

    @pytest.mark.asyncio
    async def test_find_similar_top_k(self):
        pm = PlanMemory(max_entries=10, pg_repository=None)
        plans = [_make_plan() for _ in range(6)]
        for i in range(6):
            await pm.store(f"query number {i} about coding", plans[i], success=True)

        results = await pm.find_similar("query number about coding", top_k=3)
        assert len(results) == 3

    @pytest.mark.asyncio
    async def test_find_similar_empty_returns_empty(self):
        pm = PlanMemory(pg_repository=None)
        results = await pm.find_similar("anything", top_k=5)
        assert results == []

    @pytest.mark.asyncio
    async def test_memory_backend_entry_accessible_after_pg_error(self):
        fake_repo = MagicMock()
        fake_repo.store = AsyncMock(side_effect=RuntimeError("pg write error"))
        fake_repo.find_similar = AsyncMock(side_effect=RuntimeError("pg read error"))

        pm = PlanMemory(pg_repository=fake_repo)
        plan = _make_plan()
        await pm.store("memory only after pg fail", plan, success=True)

        results = await pm.find_similar("memory only after pg fail", top_k=3)
        assert len(results) >= 1
        assert results[0].user_query == "memory only after pg fail"

    @pytest.mark.asyncio
    async def test_entry_has_embedding_dim_matches_settings(self):
        from agentportcore.engine.config.settings import get_settings
        expected_dim = get_settings().memory_pg_embedding_dim or 1024
        pm = PlanMemory(pg_repository=None)
        plan = _make_plan()
        await pm.store("embedding test", plan)
        stats = pm.stats()
        assert stats["total"] == 1

        results = await pm.find_similar("embedding", top_k=1)
        assert len(results) == 1
        assert len(results[0].query_embedding) == expected_dim