"""tests/scripts/test_import_from_agentorch.py

import_from_agentorch.py 核心函数单元测试.
不需要真实 Postgres: 用 SQLite 临时 mock schema.
"""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "import_from_agentorch.py"


@pytest.fixture()
async def sqlite_engine(tmp_path) -> AsyncEngine:
    db_path = tmp_path / "test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.execute(sa.text("CREATE TABLE IF NOT EXISTS agent_conversations (id TEXT, title TEXT)"))
        await conn.execute(sa.text("CREATE TABLE IF NOT EXISTS agent_runs (id TEXT, conversation_id TEXT)"))
        await conn.execute(sa.text("CREATE TABLE IF NOT EXISTS agent_knowledge_bases (id TEXT, name TEXT)"))
    yield engine
    await engine.dispose()


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class TestHashApiKey:
    def test_deterministic(self):
        assert hash_api_key("sk-test-123") == hash_api_key("sk-test-123")

    def test_different_keys_different_hash(self):
        assert hash_api_key("key-a") != hash_api_key("key-b")

    def test_64_char_hex(self):
        h = hash_api_key("anything")
        assert len(h) == 64
        int(h, 16)


class TestDetectSchema:
    async def test_sqlite_returns_main(self, sqlite_engine):
        mod = _load_import_module()
        schema = await mod._detect_schema(sqlite_engine)
        assert schema in ("main", "public")


class TestFetchTables:
    async def test_finds_agent_tables(self, sqlite_engine):
        mod = _load_import_module()
        tables = await mod._fetch_tables(sqlite_engine, "main")
        assert "agent_conversations" in tables
        assert "agent_runs" in tables
        assert "agent_knowledge_bases" in tables


class TestCountTable:
    async def test_counts_rows(self, sqlite_engine):
        mod = _load_import_module()
        async with sqlite_engine.begin() as conn:
            await conn.execute(sa.text("INSERT INTO agent_conversations VALUES (:a, :b)"), {"a": "c1", "b": "hello"})
            await conn.execute(sa.text("INSERT INTO agent_conversations VALUES (:a, :b)"), {"a": "c2", "b": "world"})
        count = await mod._count_table(sqlite_engine, "main", "agent_conversations")
        assert count == 2


def _load_import_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("import_from_agentorch", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
