from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.domain.dynamic.services.plan_memory import (
    PlanMemory,
    PlanMemoryEntry,
)


def _make_fake_plan():
    plan = MagicMock()
    plan.complexity_level = "L2"
    plan.plan_type = "serial"
    plan.primary_agent = "a"
    plan.nodes = []
    plan.waves = []
    return plan


@pytest.mark.asyncio
async def test_plan_memory_store_forwards_to_retriever():
    pm = PlanMemory()
    fake_retriever = MagicMock()
    fake_retriever.store = AsyncMock()
    pm._retriever = fake_retriever

    fake_embedder = MagicMock(return_value=[0.1, 0.2])
    with patch.object(PlanMemory, "_get_embedder", return_value=fake_embedder):
        await pm.store("how to cook pasta", _make_fake_plan(), success=True, latency_ms=100.0)

    fake_retriever.store.assert_awaited_once()
    args, kwargs = fake_retriever.store.call_args
    assert kwargs.get("user_input") == "how to cook pasta"
    assert kwargs.get("success_rate") == 1.0


@pytest.mark.asyncio
async def test_plan_memory_store_silently_skips_when_no_retriever():
    pm = PlanMemory()
    pm._retriever = None
    await pm.store("query", _make_fake_plan(), success=True)


@pytest.mark.asyncio
async def test_plan_memory_excludes_failed_by_default():
    pm = PlanMemory()
    fake_retriever = MagicMock()
    fake_retriever.search = AsyncMock(return_value={
        "matches": [
            {"id": 1, "user_input": "ok", "success_rate": 1.0, "complexity": "L2"},
            {"id": 2, "user_input": "bad", "success_rate": 0.0, "complexity": "L2"},
        ]
    })
    pm._retriever = fake_retriever

    results = await pm.find_similar("query", top_k=5, require_success=True)
    assert all(r.success for r in results)


@pytest.mark.asyncio
async def test_plan_memory_returns_empty_when_no_retriever():
    pm = PlanMemory()
    pm._retriever = None
    results = await pm.find_similar("anything")
    assert results == []


@pytest.mark.asyncio
async def test_plan_memory_returns_empty_when_empty():
    pm = PlanMemory()
    fake_retriever = MagicMock()
    fake_retriever.search = AsyncMock(return_value={"matches": []})
    pm._retriever = fake_retriever

    results = await pm.find_similar("anything")
    assert results == []


@pytest.mark.asyncio
async def test_plan_memory_cosine_identical():
    pm = PlanMemory()
    fake_retriever = MagicMock()
    fake_retriever.search = AsyncMock(return_value={
        "matches": [
            {"id": 1, "user_input": "unique token xyz123", "success_rate": 1.0, "complexity": "L2"},
        ]
    })
    pm._retriever = fake_retriever

    fake_embedder = MagicMock(return_value=[0.1, 0.2])
    with patch.object(PlanMemory, "_get_embedder", return_value=fake_embedder):
        await pm.store("unique token xyz123", _make_fake_plan(), success=True)

    results = await pm.find_similar("unique token xyz123", top_k=1, min_similarity=0.5)
    assert len(results) >= 1


@pytest.mark.asyncio
async def test_plan_memory_stats_when_no_retriever():
    pm = PlanMemory()
    pm._retriever = None
    stats = await pm.stats()
    assert stats["total"] == 0
    assert stats["backend"] == "unavailable"


@pytest.mark.asyncio
async def test_plan_memory_stats_forwards_to_retriever():
    pm = PlanMemory()
    fake_retriever = MagicMock()
    fake_retriever.stats = AsyncMock(return_value={"total": 5, "backend": "pgvector"})
    pm._retriever = fake_retriever

    stats = await pm.stats()
    assert stats["total"] == 5
    assert stats["backend"] == "pgvector"


def test_row_to_entry_converts_success_rate():
    row = {"id": 1, "user_input": "q", "success_rate": 1.0, "complexity": "L3"}
    entry = PlanMemory._row_to_entry(row)
    assert entry.success is True
    assert entry.complexity_level == "L3"
    assert entry.plan_id == "1"


def test_row_to_entry_low_success_rate_is_false():
    row = {"id": 2, "user_input": "q", "success_rate": 0.1, "complexity": "L2"}
    entry = PlanMemory._row_to_entry(row)
    assert entry.success is False