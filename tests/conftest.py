import pytest

pytest_plugins = ["pytest_asyncio"]


@pytest.fixture(scope="session")
def da_client():
    from fastapi.testclient import TestClient
    from agentmesh.engines.deepagents.server.main import app
    return TestClient(app)


@pytest.fixture(scope="session")
def pg_client():
    from fastapi.testclient import TestClient
    from agentmesh.engines.langgraph_pg.server.main import app
    return TestClient(app)


@pytest.fixture(scope="session")
def base_url():
    return "http://127.0.0.1:8003"


def pytest_addoption(parser):
    parser.addoption("--base-url", action="store", default="http://127.0.0.1:8003")