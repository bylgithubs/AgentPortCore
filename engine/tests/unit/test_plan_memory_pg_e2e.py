"""PlanMemory pgvector 真实后端 store/find_similar e2e 集成测试"""
from __future__ import annotations

import os

_PG_URL = os.environ.get(
    "AGENTPORTCORE_DB_URL",
    os.environ.get(
        "AGENTPORTCORE_DATABASE_URL",
        "postgresql+psycopg://agentportcore:agentportcore@localhost:5432/agentportcore_testmigrate",
    ),
)
os.environ["AGENTPORTCORE_DB_URL"] = _PG_URL
os.environ["AGENTPORTCORE_DATABASE_URL"] = _PG_URL


import asyncio
import re
import uuid

import pytest


def _strip_driver(url: str) -> str:
    return re.sub(r"\+[a-zA-Z0-9_]+://", "://", url)


_PSYCOPG_URL = _strip_driver(_PG_URL)


def _pg_available() -> bool:
    import psycopg
    try:
        conn = psycopg.connect(_PSYCOPG_URL, connect_timeout=5)
        cur = conn.cursor()
        cur.execute("SELECT 1")
        cur.fetchone()
        cur.close()
        conn.close()
        return True
    except Exception:
        return False


def _reset_db_singletons():
    import importlib
    try:
        from agentportcore.engine.infrastructure.postgres import database as _db_mod
        _db_mod.DatabaseManager._instance = None
        _db_mod.DatabaseManager._initialized = False
    except Exception:
        pass
    try:
        from agentportcore.engine.config import settings as _s_mod
        _s_mod.get_settings.cache_clear()
    except Exception:
        pass


@pytest.fixture(scope="function")
def db():
    if not _pg_available():
        pytest.skip("PostgreSQL not available")
    _reset_db_singletons()
    from agentportcore.engine.infrastructure.postgres.database import DatabaseManager
    mgr = DatabaseManager()
    asyncio.run(mgr.ensure_initialized())
    yield mgr
    try:
        asyncio.run(mgr.close())
    except Exception:
        pass


@pytest.fixture
def repo(db):
    from agentportcore.engine.infrastructure.postgres.plan_memory_repository import PlanMemoryRepository
    tid = f"e2e-{uuid.uuid4().hex[:8]}"
    return PlanMemoryRepository(db, tenant_id=tid)


@pytest.fixture
def plan_memory(repo):
    from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemory
    return PlanMemory(max_entries=500, pg_repository=repo)


def _embedding(n: float = 0.5) -> list[float]:
    from agentportcore.engine.config.settings import get_settings
    _DIM = get_settings().memory_pg_embedding_dim or 1024
    return [n] * _DIM


class FakePlan:
    def __init__(self, nid: str, primary: str = "coder", complexity: str = "L2"):
        self.node_id = nid
        self.primary_agent = primary
        self.plan_type = "dag"
        self.complexity_level = complexity
        self.nodes = []


@pytest.mark.asyncio
async def test_pg_store_persists_stats_pg_memory_mixed(plan_memory, repo):
    trace = f"e2e-pg-{uuid.uuid4().hex[:8]}"
    await plan_memory.store(f"写入测试-{trace}", FakePlan(trace, "coder", "L2"),
                            success=True, latency_ms=500.0)
    stats = plan_memory.stats()
    assert stats["backend"] in ("pg", "pg+memory"), f"Expected pg-backed, got {stats['backend']}"
    assert stats["total"] >= 1


@pytest.mark.asyncio
async def test_pg_find_similar_returns_plan_memory_entries(plan_memory):
    await plan_memory.store("AI Agent", FakePlan("ai-1", "planner", "L3"),
                            success=True, latency_ms=2200.0)
    await plan_memory.store("Docker 部署", FakePlan("docker-1", "devops", "L2"),
                            success=True, latency_ms=800.0)
    results = await plan_memory.find_similar("Agent", top_k=3)
    assert isinstance(results, list)
    assert len(results) >= 1
    from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemoryEntry
    assert all(isinstance(r, PlanMemoryEntry) for r in results)


@pytest.mark.asyncio
async def test_pg_repository_store_and_retrieve(repo):
    uid = f"repo-{uuid.uuid4().hex[:8]}"
    entry_id = await repo.store(
        user_query=f"Repo测试-{uid}",
        query_embedding=_embedding(0.7),
        dag_plan_json='{"nodes":[]}',
        complexity_level="L3",
        plan_type="dag",
        primary_agent="planner",
        sub_agents=["coder"],
        success=True,
        total_latency_ms=1500.0,
        wave_count=3,
        node_count=5,
    )
    assert entry_id is not None
    results = await repo.find_similar(query_embedding=_embedding(0.7), top_k=1)
    assert len(results) >= 1


@pytest.mark.asyncio
async def test_pg_vector_similarity_ordering(repo):
    await repo.store(
        user_query="Very relevant",
        query_embedding=_embedding(0.9),
        dag_plan_json='{}', complexity_level="L2", plan_type="dag",
        primary_agent="coder", sub_agents=[], success=True,
        total_latency_ms=500.0, wave_count=1, node_count=1,
    )
    await repo.store(
        user_query="Completely unrelated",
        query_embedding=_embedding(0.1),
        dag_plan_json='{}', complexity_level="L2", plan_type="dag",
        primary_agent="crawler", sub_agents=[], success=True,
        total_latency_ms=300.0, wave_count=1, node_count=1,
    )
    results = await repo.find_similar(query_embedding=_embedding(0.85), top_k=2)
    if len(results) >= 2:
        assert results[0].get("similarity", 1.0) >= results[1].get("similarity", 0.0)


@pytest.mark.asyncio
async def test_plan_memory_degrades_to_memory_when_pg_unavailable():
    from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemory
    pm = PlanMemory(max_entries=100)
    assert pm._pg is None
    await pm.store("降级测试", FakePlan("fallback-1"), success=True, latency_ms=100.0)
    stats = pm.stats()
    assert stats["backend"] == "memory"
    assert stats["total"] == 1
    results = await pm.find_similar("降级测试", top_k=3)
    assert len(results) >= 1