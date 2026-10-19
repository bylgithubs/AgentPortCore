import pytest

pytest_plugins = ["pytest_asyncio"]


@pytest.fixture(scope="session")
def engine_client():
    from agentmesh.engine.server.main import app
    from fastapi.testclient import TestClient

    return TestClient(app)


@pytest.fixture(scope="session")
def base_url():
    return "http://127.0.0.1:5050"


def pytest_addoption(parser):
    parser.addoption("--base-url", action="store", default="http://127.0.0.1:5050")
