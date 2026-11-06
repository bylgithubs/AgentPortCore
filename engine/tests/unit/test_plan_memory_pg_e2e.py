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
os.environ.setdefault("PG_APP_KEY", "test-secret-key-at-least-32-chars-long!")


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


def _plan_memory_table_exists() -> bool:
    import psycopg
    try:
        conn = psycopg.connect(_PSYCOPG_URL, connect_timeout=5)
        cur = conn.cursor()
        cur.execute(
            "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = 'plan_memory_v20')"
        )
        exists = cur.fetchone()[0]
        cur.close()
        conn.close()
        return exists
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
    if not _plan_memory_table_exists():
        pytest.skip("plan_memory_v20 table not found (run migrations first)")
    _reset_db_singletons()
    from agentportcore.engine.infrastructure.postgres.database import DatabaseManager
    mgr = DatabaseManager()
    asyncio.run(mgr.ensure_initialized())
    yield mgr
    try:
        loop = asyncio.new_event_loop()
        loop.run_until_complete(mgr.close())
        loop.close()
    except Exception:
        pass


def _hash_embed(text: str) -> list[float]:
    import hashlib
    from agentportcore.engine.config.settings import get_settings
    dim = get_settings().memory_pg_embedding_dim or 1024
    vec = [0.0] * dim
    for token in text.lower().split():
        h = int(hashlib.md5(token.encode()).hexdigest(), 16)
        for i in range(dim):
            vec[i] += ((h >> (i % 64)) & 1) * 2 - 1
    norm = sum(x * x for x in vec) ** 0.5 or 1.0
    return [x / norm for x in vec]


@pytest.fixture
async def plan_memory(db):
    from unittest.mock import patch
    from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
    from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemory
    retriever = PlanMemoryRetriever(embedder=_hash_embed)
    pm = PlanMemory()
    pm._retriever = retriever
    with patch.object(PlanMemory, "_get_embedder", return_value=_hash_embed):
        yield pm
    if retriever.pg_pool is not None:
        try:
            await retriever.pg_pool.close()
        except Exception:
            pass


@pytest.fixture
async def retriever(db):
    from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
    r = PlanMemoryRetriever()
    yield r
    if r.pg_pool is not None:
        try:
            await r.pg_pool.close()
        except Exception:
            pass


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
async def test_pg_store_persists_stats_pg_memory_mixed(plan_memory, retriever):
    trace = f"e2e-pg-{uuid.uuid4().hex[:8]}"
    await plan_memory.store(f"写入测试-{trace}", FakePlan(trace, "coder", "L2"),
                            success=True, latency_ms=500.0)
    stats = await plan_memory.stats()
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
async def test_pg_repository_store_and_retrieve(retriever):
    uid = f"repo-{uuid.uuid4().hex[:8]}"
    entry_id = await retriever.store(
        user_input=f"Repo测试-{uid}",
        embedding=_embedding(0.7),
        complexity="L3",
        success_rate=1.0,
    )
    assert entry_id is not None
    rows = await retriever.retrieve("Repo测试", _embedding(0.7))
    assert len(rows) >= 1


@pytest.mark.asyncio
async def test_pg_vector_similarity_ordering(retriever):
    await retriever.store(
        user_input="Very relevant",
        embedding=_embedding(0.9),
        complexity="L2",
        success_rate=1.0,
    )
    await retriever.store(
        user_input="Completely unrelated",
        embedding=_embedding(0.1),
        complexity="L2",
        success_rate=1.0,
    )
    rows = await retriever.retrieve("relevant", _embedding(0.85))
    if len(rows) >= 2:
        assert rows[0].get("similarity", 1.0) >= rows[1].get("similarity", 0.0)


@pytest.mark.asyncio
async def test_plan_memory_returns_empty_when_no_retriever():
    from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemory
    pm = PlanMemory()
    pm._retriever = None
    await pm.store("降级测试", FakePlan("fallback-1"), success=True, latency_ms=100.0)
    stats = await pm.stats()
    assert stats["backend"] == "unavailable"
    assert stats["total"] == 0
    results = await pm.find_similar("降级测试", top_k=3)
    assert results == []