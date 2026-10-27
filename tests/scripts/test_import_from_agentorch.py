"""tests/scripts/test_import_from_agentorch.py

import_from_agentorch.py 核心函数单元测试.
不需要真实 Postgres: 用 SQLite 临时 mock schema.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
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


class TestEndToEndSQLiteMigration:
    """Source → Target 全链路迁移."""

    async def test_full_migration_dry_run(self, tmp_path):
        src_db = tmp_path / "src.db"
        dst_db = tmp_path / "dst.db"

        from sqlalchemy.ext.asyncio import create_async_engine

        src_eng = create_async_engine(f"sqlite+aiosqlite:///{src_db}")
        dst_eng = create_async_engine(f"sqlite+aiosqlite:///{dst_db}")

        async with src_eng.begin() as conn:
            await conn.execute(sa.text("CREATE TABLE conversations (conversation_id TEXT PRIMARY KEY, title TEXT, tenant_id TEXT)"))
            await conn.execute(sa.text("CREATE TABLE agent_runs (run_id TEXT PRIMARY KEY, conversation_id TEXT, status TEXT)"))
            await conn.execute(sa.text("INSERT INTO conversations VALUES (:a, :b, :c)"), {"a": "conv-1", "b": "Hello", "c": "acme"})
            await conn.execute(sa.text("INSERT INTO conversations VALUES (:a, :b, :c)"), {"a": "conv-2", "b": "World", "c": "acme"})
            await conn.execute(sa.text("INSERT INTO agent_runs VALUES (:a, :b, :c)"), {"a": "run-1", "b": "conv-1", "c": "done"})

        await src_eng.dispose()
        await dst_eng.dispose()

        mod = _load_import_module()
        result = await mod.migrate(
            source_url=f"sqlite+aiosqlite:///{src_db}",
            target_url=f"sqlite+aiosqlite:///{dst_db}",
            tenant="acme-corp",
            mode="dry-run",
        )
        assert result == 3

    async def test_full_migration_apply(self, tmp_path):
        src_db = tmp_path / "src2.db"
        dst_db = tmp_path / "dst2.db"

        from sqlalchemy.ext.asyncio import create_async_engine

        src_eng = create_async_engine(f"sqlite+aiosqlite:///{src_db}")
        dst_eng = create_async_engine(f"sqlite+aiosqlite:///{dst_db}")

        async with src_eng.begin() as conn:
            await conn.execute(sa.text("CREATE TABLE conversations (conversation_id TEXT PRIMARY KEY, title TEXT)"))
            await conn.execute(sa.text("CREATE TABLE agent_runs (run_id TEXT PRIMARY KEY, conversation_id TEXT, status TEXT)"))
            await conn.execute(sa.text("INSERT INTO conversations VALUES (:a, :b)"), {"a": "conv-1", "b": "Hello"})
            await conn.execute(sa.text("INSERT INTO conversations VALUES (:a, :b)"), {"a": "conv-2", "b": "World"})
            await conn.execute(sa.text("INSERT INTO agent_runs VALUES (:a, :b, :c)"), {"a": "run-1", "b": "conv-1", "c": "running"})

        async with dst_eng.begin() as conn:
            await conn.execute(sa.text("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT, tenant_id TEXT)"))
            await conn.execute(sa.text("CREATE TABLE agent_runs (run_id TEXT PRIMARY KEY, conversation_id TEXT, status TEXT, tenant_id TEXT)"))

        await src_eng.dispose()
        await dst_eng.dispose()

        mod = _load_import_module()
        result = await mod.migrate(
            source_url=f"sqlite+aiosqlite:///{src_db}",
            target_url=f"sqlite+aiosqlite:///{dst_db}",
            tenant="acme-corp",
            mode="apply",
        )
        assert result == 3

        dst_check = create_async_engine(f"sqlite+aiosqlite:///{dst_db}")
        async with dst_check.connect() as conn:
            cnt = (await conn.execute(sa.text("SELECT COUNT(*) FROM sessions WHERE tenant_id='acme-corp'"))).scalar()
            assert cnt == 2
            cnt2 = (await conn.execute(sa.text("SELECT COUNT(*) FROM agent_runs"))).scalar()
            assert cnt2 == 1
        await dst_check.dispose()

class TestColumnMapping:
    async def test_column_rename_applied(self, tmp_path):
        src_db = tmp_path / "src.db"
        dst_db = tmp_path / "dst.db"

        from sqlalchemy.ext.asyncio import create_async_engine

        src_eng = create_async_engine(f"sqlite+aiosqlite:///{src_db}")
        dst_eng = create_async_engine(f"sqlite+aiosqlite:///{dst_db}")

        async with src_eng.begin() as conn:
            await conn.execute(sa.text("CREATE TABLE conversations (conversation_id TEXT PRIMARY KEY, title TEXT)"))
            await conn.execute(sa.text("INSERT INTO conversations VALUES (:a, :b)"), {"a": "conv-1", "b": "Renamed"})

        async with dst_eng.begin() as conn:
            await conn.execute(sa.text("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT, tenant_id TEXT)"))

        await src_eng.dispose()
        await dst_eng.dispose()

        mod = _load_import_module()
        result = await mod.migrate(
            source_url=f"sqlite+aiosqlite:///{src_db}",
            target_url=f"sqlite+aiosqlite:///{dst_db}",
            tenant="acme",
            mode="apply",
        )
        assert result == 1

        dst_check = create_async_engine(f"sqlite+aiosqlite:///{dst_db}")
        async with dst_check.connect() as conn:
            row = (await conn.execute(sa.text("SELECT session_id, title, tenant_id FROM sessions"))).fetchone()
            assert row is not None
            assert row[0] == "conv-1"
            assert row[1] == "Renamed"
            assert row[2] == "acme"
        await dst_check.dispose()


class TestDSNResolution:
    def test_url_direct(self, tmp_path):
        os.environ.clear()
        mod = _load_import_module()
        assert mod._resolve_dsn("sqlite:///x.db", None, None, "source") == "sqlite:///x.db"

    def test_dsn_from_env(self, monkeypatch):
        os.environ.clear()
        monkeypatch.setenv("TEST_DSN", "sqlite:///env.db")
        mod = _load_import_module()
        assert mod._resolve_dsn(None, "TEST_DSN", None, "source") == "sqlite:///env.db"

    def test_dsn_from_file(self, tmp_path):
        f = tmp_path / "dsn.txt"
        f.write_text("sqlite:///file.db")
        mod = _load_import_module()
        assert mod._resolve_dsn(None, None, str(f), "source") == "sqlite:///file.db"

    def test_dsn_env_missing_exit(self):
        import os as _os
        _os.environ.clear()
        mod = _load_import_module()
        try:
            mod._resolve_dsn(None, "NO_SUCH_VAR_12345", None, "source")
            assert False, "should have raised"
        except SystemExit as e:
            assert "NO_SUCH_VAR_12345" in str(e)

    def test_dsn_file_missing_exit(self):
        mod = _load_import_module()
        try:
            mod._resolve_dsn(None, None, "/nonexistent/path/dsn.txt", "source")
            assert False
        except SystemExit:
            pass

