import asyncio

import pytest

pytest_plugins = ["pytest_asyncio"]


def _check_postgres():
    try:
        import asyncpg

        async def _try():
            conn = await asyncpg.connect(timeout=3)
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
    from agenthexcore.engine.server.main import app
    from fastapi.testclient import TestClient

    return TestClient(app)


@pytest.fixture(scope="session")
def base_url():
    return "http://127.0.0.1:5050"


def pytest_addoption(parser):
    parser.addoption("--base-url", action="store", default="http://127.0.0.1:5050")
