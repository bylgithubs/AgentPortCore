import pytest


@pytest.mark.e2e
def test_deepagents_health(da_client):
    resp = da_client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.e2e
def test_deepagents_create_and_get_run(da_client):
    create = da_client.post("/api/v1/runs", json={
        "conversation_thread_id": "t-e2e-da",
        "uid": "e2e",
        "agent_slug": "simple-chat",
        "input": {"message": "e2e test"},
    })
    assert create.status_code == 200
    run_id = create.json()["id"]

    import time
    for _ in range(10):
        time.sleep(0.5)
        got = da_client.get(f"/api/v1/runs/{run_id}")
        if got.json()["status"] in ("completed", "failed"):
            break

    assert got.status_code == 200
    assert got.json()["status"] == "completed"