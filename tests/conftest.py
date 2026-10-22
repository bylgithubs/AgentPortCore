import asyncio
import os

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite://")

import pytest

pytest_plugins = ["pytest_asyncio"]


def _check_postgres():
    _db_url = os.environ.get("DATABASE_URL", "")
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
    for item in items:
        if (
            "sandbox_api" in item.nodeid
            or "sandbox_persistence" in item.nodeid
            or "port_adapter_contract" in item.nodeid
        ):
            item.add_marker(skip_pg)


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
