from __future__ import annotations

import pytest

from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemory


class _FakePlan:
    def __init__(self, plan_type="serial", primary_agent="a", nodes=None, waves=None):
        self.plan_type = plan_type
        self.primary_agent = primary_agent
        self.nodes = nodes or []
        self.waves = waves or []
        self.complexity_level = "L2"

    def to_json(self):
        return '{"plan_type": "%s"}' % self.plan_type


@pytest.mark.asyncio
async def test_plan_memory_store_and_find():
    pm = PlanMemory()
    plan1 = _FakePlan(nodes=[type("N", (), {"node_id": "n1", "agent_slug": "searcher"})()])
    plan2 = _FakePlan(nodes=[type("N", (), {"node_id": "n2", "agent_slug": "writer"})()])

    await pm.store("how to cook pasta", plan1, success=True, latency_ms=100.0)
    await pm.store("how to write a blog", plan2, success=True, latency_ms=200.0)

    results = await pm.find_similar("cook pasta", top_k=2)
    assert len(results) >= 1
    best = results[0]
    assert best.success is True
    assert best.total_latency_ms == 100.0


@pytest.mark.asyncio
async def test_plan_memory_excludes_failed_by_default():
    pm = PlanMemory()
    plan_ok = _FakePlan(nodes=[])
    plan_bad = _FakePlan(nodes=[])

    await pm.store("same query", plan_ok, success=True, latency_ms=50.0)
    await pm.store("same query", plan_bad, success=False, latency_ms=99.0)

    results = await pm.find_similar("same query", top_k=5, require_success=True)
    assert all(r.success for r in results)


@pytest.mark.asyncio
async def test_plan_memory_returns_empty_when_empty():
    pm = PlanMemory()
    results = await pm.find_similar("anything")
    assert results == []


@pytest.mark.asyncio
async def test_plan_memory_cosine_identical():
    pm = PlanMemory()
    plan = _FakePlan(nodes=[])
    await pm.store("unique token xyz123", plan, success=True)
    results = await pm.find_similar("unique token xyz123", top_k=1, min_similarity=0.5)
    assert len(results) >= 1


def test_plan_memory_stats():
    pm = PlanMemory()
    stats = pm.stats()
    assert stats["total"] == 0
    assert stats["backend"] == "memory"


def test_plan_memory_cosine_sim_edge_cases():
    assert PlanMemory._cosine_sim([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert PlanMemory._cosine_sim([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert PlanMemory._cosine_sim([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)
    assert PlanMemory._cosine_sim([1.0], [1.0, 0.0]) == 0.0


def test_plan_memory_hash_embedding_dim():
    vec = PlanMemory._hash_embedding("test", dim=128)
    assert len(vec) == 128
    assert abs(sum(x * x for x in vec) ** 0.5 - 1.0) < 1e-6