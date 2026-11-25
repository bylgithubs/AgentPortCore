from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemory


def _make_fake_plan():
    plan = MagicMock()
    plan.complexity_level = "L2"
    plan.plan_type = "dag"
    plan.primary_agent = "agent-a"
    plan.nodes = []
    plan.waves = []
    return plan


class TestPlanMemoryFacade:
    @pytest.mark.asyncio
    async def test_store_skips_when_no_retriever(self):
        pm = PlanMemory()
        pm._retriever = None
        await pm.store("hello world", _make_fake_plan(), success=True, latency_ms=123.0)

    @pytest.mark.asyncio
    async def test_store_forwards_success_rate(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.store = AsyncMock()
        pm._retriever = fake_retriever

        fake_embedder = MagicMock(return_value=[0.1])
        with patch.object(PlanMemory, "_get_embedder", return_value=fake_embedder):
            await pm.store("pg query", _make_fake_plan(), success=True)

        fake_retriever.store.assert_awaited_once()
        _, kwargs = fake_retriever.store.call_args
        assert kwargs["success_rate"] == 1.0

    @pytest.mark.asyncio
    async def test_store_forwards_failure_rate(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.store = AsyncMock()
        pm._retriever = fake_retriever

        fake_embedder = MagicMock(return_value=[0.1])
        with patch.object(PlanMemory, "_get_embedder", return_value=fake_embedder):
            await pm.store("pg query", _make_fake_plan(), success=False)

        fake_retriever.store.assert_awaited_once()
        _, kwargs = fake_retriever.store.call_args
        assert kwargs["success_rate"] == 0.0

    @pytest.mark.asyncio
    async def test_find_similar_returns_empty_when_no_retriever(self):
        pm = PlanMemory()
        pm._retriever = None
        results = await pm.find_similar("anything", top_k=5)
        assert results == []

    @pytest.mark.asyncio
    async def test_find_similar_forwards_to_retriever(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.search = AsyncMock(return_value={
            "matches": [
                {"id": 1, "user_input": "q1", "success_rate": 1.0, "complexity": "L2"},
            ]
        })
        pm._retriever = fake_retriever

        results = await pm.find_similar("q1", top_k=3)
        assert len(results) == 1
        assert results[0].user_query == "q1"

    @pytest.mark.asyncio
    async def test_find_similar_respects_top_k(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.search = AsyncMock(return_value={
            "matches": [
                {"id": i, "user_input": f"q{i}", "success_rate": 1.0, "complexity": "L2"}
                for i in range(6)
            ]
        })
        pm._retriever = fake_retriever

        results = await pm.find_similar("query", top_k=3)
        assert len(results) == 3

    @pytest.mark.asyncio
    async def test_find_similar_empty_returns_empty(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.search = AsyncMock(return_value={"matches": []})
        pm._retriever = fake_retriever

        results = await pm.find_similar("anything", top_k=5)
        assert results == []

    @pytest.mark.asyncio
    async def test_find_similar_handles_retriever_exception(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.search = AsyncMock(side_effect=RuntimeError("pg down"))
        pm._retriever = fake_retriever

        results = await pm.find_similar("anything", top_k=5)
        assert results == []

    @pytest.mark.asyncio
    async def test_stats_no_retriever(self):
        pm = PlanMemory()
        pm._retriever = None
        stats = await pm.stats()
        assert stats["total"] == 0
        assert stats["backend"] == "unavailable"

    @pytest.mark.asyncio
    async def test_stats_forwards_to_retriever(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.stats = AsyncMock(return_value={"total": 10, "backend": "pgvector"})
        pm._retriever = fake_retriever

        stats = await pm.stats()
        assert stats["total"] == 10

    @pytest.mark.asyncio
    async def test_apply_feedback_no_retriever(self):
        pm = PlanMemory()
        pm._retriever = None
        result = pm.apply_feedback("1", 0.8)
        assert result is False

    @pytest.mark.asyncio
    async def test_apply_feedback_async_no_retriever(self):
        pm = PlanMemory()
        pm._retriever = None
        result = await pm.apply_feedback_async("1", 0.8)
        assert result is False

    @pytest.mark.asyncio
    async def test_apply_feedback_async_awaits_retriever(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.apply_feedback = AsyncMock(return_value=True)
        pm._retriever = fake_retriever

        result = await pm.apply_feedback_async("42", 0.9, comment="good")

        assert result is True
        fake_retriever.apply_feedback.assert_awaited_once_with(
            plan_id=42, success=True, score=0.9, tenant_id="global", comment="good"
        )

    @pytest.mark.asyncio
    async def test_store_skips_when_embedder_unavailable(self):
        pm = PlanMemory()
        fake_retriever = MagicMock()
        fake_retriever.store = AsyncMock()
        pm._retriever = fake_retriever

        with patch.object(PlanMemory, "_get_embedder", return_value=None):
            await pm.store("query", _make_fake_plan(), success=True)

        fake_retriever.store.assert_not_awaited()