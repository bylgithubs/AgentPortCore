from __future__ import annotations

import os
from unittest.mock import ANY, MagicMock, patch

import pytest

from agentportcore.engine.planning import store_factory


class TestGetDsn:
    def test_returns_env_var_when_set(self):
        with patch.dict(os.environ, {"LANGGRAPH_POSTGRES_DSN": "postgresql://env:5432/db"}):
            assert store_factory._get_dsn() == "postgresql://env:5432/db"

    def test_returns_none_when_no_env_and_no_settings(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch("agentportcore.engine.config.settings.get_settings", side_effect=Exception("no settings")):
                assert store_factory._get_dsn() is None

    def test_strips_driver_suffix_from_settings_dsn(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch("agentportcore.engine.config.settings.get_settings") as gs:
                gs.return_value.database_url = "postgresql+psycopg://user:pass@localhost/db"
                dsn = store_factory._get_dsn()
                assert dsn == "postgresql://user:pass@localhost/db"

    def test_returns_none_when_settings_dsn_empty(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch("agentportcore.engine.config.settings.get_settings") as gs:
                gs.return_value.database_url = ""
                assert store_factory._get_dsn() is None


class TestCreateStore:
    def test_fallback_to_in_memory_when_no_dsn(self):
        with patch.object(store_factory, "_get_dsn", return_value=None):
            store = store_factory.create_store()
            assert store is not None
            assert store.__class__.__name__ == "InMemoryStore"

    def test_returns_none_when_in_memory_import_fails(self):
        with patch.object(store_factory, "_get_dsn", return_value=None):
            with patch.dict("sys.modules", {"langgraph.store.memory": None}):
                store = store_factory.create_store()
                assert store is None

    def test_postgres_store_created_when_dsn_present(self):
        with patch.object(store_factory, "_get_dsn", return_value="postgresql://localhost/db"):
            with patch("psycopg.connect") as mock_connect:
                fake_conn = MagicMock()
                mock_connect.return_value = fake_conn
                fake_store = MagicMock()
                with patch("langgraph.store.postgres.PostgresStore", return_value=fake_store) as MockStore:
                    store = store_factory.create_store()
                    mock_connect.assert_called_once_with("postgresql://localhost/db", cursor_factory=ANY, autocommit=True)
                    MockStore.assert_called_once_with(fake_conn)
                    fake_store.setup.assert_called_once()
                    assert store is fake_store
                    store_factory._active_connections.clear()

    def test_postgres_store_setup_exception_is_swallowed(self):
        with patch.object(store_factory, "_get_dsn", return_value="postgresql://localhost/db"):
            with patch("psycopg.connect"):
                fake_store = MagicMock()
                fake_store.setup.side_effect = RuntimeError("tables exist")
                with patch("langgraph.store.postgres.PostgresStore", return_value=fake_store):
                    store = store_factory.create_store()
                    assert store is fake_store
                    store_factory._active_connections.clear()

    def test_postgres_store_failure_fallback_to_in_memory(self):
        with patch.object(store_factory, "_get_dsn", return_value="postgresql://localhost/db"):
            with patch("psycopg.connect", side_effect=RuntimeError("conn failed")):
                store = store_factory.create_store()
                assert store.__class__.__name__ == "InMemoryStore"


class TestCreateCheckpointer:
    def test_fallback_to_memory_saver_when_no_dsn(self):
        with patch.object(store_factory, "_get_dsn", return_value=None):
            cp = store_factory.create_checkpointer()
            assert cp is not None
            assert cp.__class__.__name__ in ("MemorySaver", "InMemorySaver")

    def test_returns_none_when_memory_saver_import_fails(self):
        with patch.object(store_factory, "_get_dsn", return_value=None):
            with patch.dict("sys.modules", {"langgraph.checkpoint.memory": None}):
                cp = store_factory.create_checkpointer()
                assert cp is None

    def test_postgres_saver_created_when_dsn_present(self):
        with patch.object(store_factory, "_get_dsn", return_value="postgresql://localhost/db"):
            fake_saver = MagicMock()
            with patch("langgraph.checkpoint.postgres.PostgresSaver") as MockSaver:
                MockSaver.from_conn_string.return_value = fake_saver
                cp = store_factory.create_checkpointer()
                MockSaver.from_conn_string.assert_called_once_with("postgresql://localhost/db")
                assert cp is fake_saver

    def test_postgres_saver_failure_fallback_to_memory(self):
        with patch.object(store_factory, "_get_dsn", return_value="postgresql://localhost/db"):
            with patch("langgraph.checkpoint.postgres.PostgresSaver.from_conn_string", side_effect=RuntimeError("init failed")):
                cp = store_factory.create_checkpointer()
                assert cp.__class__.__name__ in ("MemorySaver", "InMemorySaver")


class TestShutdownStore:
    @pytest.mark.asyncio
    async def test_closes_all_active_connections(self):
        class FakeConn:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        conn1, conn2 = FakeConn(), FakeConn()
        store_factory._active_connections.extend([conn1, conn2])
        await store_factory.shutdown_store()
        assert conn1.closed
        assert conn2.closed
        assert store_factory._active_connections == []

    @pytest.mark.asyncio
    async def test_handles_close_exception(self):
        class BadConn:
            def close(self):
                raise RuntimeError("close failed")

        store_factory._active_connections.append(BadConn())
        await store_factory.shutdown_store()
        assert store_factory._active_connections == []