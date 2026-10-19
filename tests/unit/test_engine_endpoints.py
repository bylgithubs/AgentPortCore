import pytest
from agentmesh.engine.server.main import app
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def client():
    return TestClient(app)


class TestHealthEndpoint:
    def test_health_ok(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["service"] == "AgentMesh"
        assert "version" in data
        assert "database" in data
        assert "scheduler" in data


class TestOpenAPI:
    def test_openapi_routes_exist(self, client):
        resp = client.get("/openapi.json")
        assert resp.status_code == 200
        paths = resp.json().get("paths", {})
        assert len(paths) > 100
        assert "/health" in paths
        assert "/v1/runs" in paths
        assert "/v1/threads" in paths
        assert "/v1/knowledge/kbs" in paths
        assert "/v1/scheduler/stats" in paths
        assert "/v1/tokens/stats" in paths

    def test_core_routers_included(self, client):
        resp = client.get("/openapi.json")
        paths = set(resp.json().get("paths", {}).keys())
        expected_prefixes = [
            "/v1/runs",
            "/v1/threads",
            "/v1/knowledge",
            "/v1/scheduler",
            "/v1/tokens",
            "/v1/federation",
            "/v1/collaborations",
            "/v1/metrics",
            "/a2a",
            "/mcp",
        ]
        for prefix in expected_prefixes:
            matching = [p for p in paths if p.startswith(prefix)]
            assert len(matching) > 0, f"No routes found for prefix: {prefix}"

    def test_engine_name_not_agentorch(self, client):
        resp = client.get("/openapi.json")
        text = resp.text.lower()
        assert "agentorch" not in text
        assert "agentmesh" in text

    def test_metrics_routes(self, client):
        resp = client.get("/openapi.json")
        paths = set(resp.json().get("paths", {}).keys())
        assert "/v1/metrics/prometheus" in paths
        assert "/v1/metrics/" in paths or any("metrics" in p for p in paths)


class TestProtocolEndpoints:
    def test_mcp_tools_route_exists(self, client):
        resp = client.get("/openapi.json")
        paths = resp.json().get("paths", {})
        assert any("/mcp" in p for p in paths)

    def test_a2a_routes_exist(self, client):
        resp = client.get("/openapi.json")
        paths = resp.json().get("paths", {})
        assert any("/a2a" in p for p in paths)


class TestValidationErrors:
    def test_engine_app_loads(self):
        from agentmesh.engine.server.main import app

        assert app.title == "AgentMesh Engine" or "AgentMesh" in app.title
