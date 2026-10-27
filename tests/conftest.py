import asyncio
import os

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite://")
os.environ["AGENTPORTCORE_DATABASE_URL"] = "sqlite+aiosqlite://"
os.environ["AGENTPORTCORE_DB_URL"] = "sqlite+aiosqlite://"

import pytest

pytest_plugins = ["pytest_asyncio"]


def _check_postgres():
    _db_url = os.environ.get("AGENTPORTCORE_DB_URL") or os.environ.get("DATABASE_URL", "")
    if not (_db_url.startswith("postgresql") or _db_url.startswith("postgres")):
        return False
    try:
        from sqlalchemy import make_url

        u = make_url(_db_url)
        host = u.host or "localhost"
        port = u.port or 5432
        user = u.username or "postgres"
        pwd = u.password or ""
        db = u.database or "postgres"
    except Exception:
        return False

    try:
        import asyncpg

        async def _try():
            conn = await asyncpg.connect(host=host, port=port, user=user, password=pwd, database=db, timeout=3)
            await conn.close()

        asyncio.run(_try())
        return True
    except Exception:
        return False


PG_AVAILABLE = _check_postgres()


def pytest_collection_modifyitems(config, items):
    if PG_AVAILABLE:
        return
    skip_pg = pytest.mark.skip(reason="Postgres not available")
    skip_db = pytest.mark.skip(reason="SQLite JSONB not supported — requires Postgres")
    has_flaky = False
    try:
        from pytest_rerunfailures import reruns  # noqa: F401

        has_flaky = True
    except ImportError:
        has_flaky = False
    for item in items:
        if (
            "sandbox_api" in item.nodeid
            or "sandbox_persistence" in item.nodeid
            or "port_adapter_contract" in item.nodeid
        ):
            item.add_marker(skip_pg)
        if "test_port_api_e2e" in item.nodeid or "test_fusion_part2" in item.nodeid:
            item.add_marker(skip_db)
        if "test_mcp_protocol" in item.nodeid and has_flaky:
            item.add_marker(pytest.mark.flaky(reruns=2, reruns_delay=1))


@pytest.fixture(scope="function")
def reset_db():
    """Optional fixture that resets the DatabaseManager singleton before and after the test.

    Use when a test needs a different database_url (e.g. switching from SQLite to Postgres)
    or when the singleton engine state must be cleared between tests.
    Mark the test with ``@pytest.mark.usefixtures("reset_db")`` or request it as a parameter.
    """
    from agentportcore.engine.infrastructure.postgres.database import DatabaseManager

    DatabaseManager.reset()
    try:
        yield
    finally:
        DatabaseManager.reset()


@pytest.fixture(scope="session")
def engine_client():
    from agentportcore.engine.server.main import app
    from fastapi.testclient import TestClient

    return TestClient(app)


@pytest.fixture(scope="session")
def base_url():
    return "http://127.0.0.1:5050"


def pytest_addoption(parser):
    parser.addoption("--base-url", action="store", default="http://127.0.0.1:5050")