from __future__ import annotations

import pytest


def test_run_resume_endpoint_exists_in_openapi():
    from fastapi.testclient import TestClient
    from agentmesh.engines.langgraph_pg.server.main import app

    client = TestClient(app)
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()
    paths = schema.get("paths", {})
    resume_path = "/api/v1/runs/{run_id}/resume"
    assert resume_path in paths, f"resume path {resume_path} missing from OpenAPI"
    assert "post" in paths[resume_path], "resume endpoint needs POST method"


def test_run_routes_in_openapi():
    from fastapi.testclient import TestClient
    from agentmesh.engines.langgraph_pg.server.main import app

    client = TestClient(app)
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    paths = list(resp.json().get("paths", {}).keys())
    run_paths = [p for p in paths if "/runs" in p]
    assert len(run_paths) >= 5, f"expect >=5 run routes, got {len(run_paths)}: {run_paths}"
