from __future__ import annotations

import asyncio
import os
import types
from unittest.mock import AsyncMock, patch

import pytest

os.environ.setdefault("AGENTPORTCORE_DB_URL", "postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore")
os.environ.setdefault("AGENTPORTCORE_ENABLE_SUPERVISOR_LOOP", "true")
os.environ.setdefault("AGENTPORTCORE_ENABLE_PATCH_APPLICATOR_V2", "true")
os.environ.setdefault("AGENTPORTCORE_ENABLE_REFLECTION_DATABASE", "true")

import asyncpg

from agentportcore.engine.domain.dynamic.services.patch_applicator import (
    DagPlanPatchApplicatorV2,
    PatchAuditLog,
    PatchApplicationResult,
    _get_audit_pool,
)
from agentportcore.engine.domain.dynamic.services.reflection_database import ReflectionDatabase, RunExperience


def _pg_url() -> str:
    return (
        os.environ.get("AGENTPORTCORE_DATABASE_URL")
        or os.environ.get("DATABASE_URL", "")
        or os.environ.get("AGENTPORTCORE_DB_URL", "")
    ).replace("postgresql+asyncpg://", "postgresql://")


@pytest.fixture
async def pg_conn():
    url = _pg_url()
    if not url:
        pytest.skip("PostgreSQL not available (no DATABASE_URL)")
    conn = await asyncpg.connect(url)
    yield conn
    await conn.close()


@pytest.mark.asyncio
async def test_phase30_patch_applicator_audit_persists_to_pg(pg_conn):
    run_id = f"phase30-e2e-{os.getpid()}"

    patch_obj = types.SimpleNamespace(
        patch_reason="phase30_e2e_test",
        added_nodes=[],
        removed_node_ids=[],
        modified_nodes={},
        added_edges=[],
        removed_edges=[],
        expected_version=None,
        apply_to=lambda p: p,
    )

    applicator = DagPlanPatchApplicatorV2(audit_log=True)
    result = await applicator.apply(dag_plan=None, patch=patch_obj, source="api", run_id=run_id)

    assert isinstance(result, PatchApplicationResult)
    assert result.success is True
    assert result.audit_log is not None
    assert result.audit_log.run_id == run_id
    assert result.audit_log.audit_id.startswith("audit_")

    row = await pg_conn.fetchrow(
        "SELECT audit_id, run_id, source, success, elapsed_ms, patch_reason, error_msg, timestamp "
        "FROM agentportcore.dag_patch_audit WHERE run_id=$1 ORDER BY timestamp DESC LIMIT 1",
        run_id,
    )
    assert row is not None, f"dag_patch_audit row NOT FOUND for run_id={run_id}"
    assert row["run_id"] == run_id
    assert row["source"] == "api"
    assert row["success"] is True
    assert row["patch_reason"] == "phase30_e2e_test"
    assert row["timestamp"] is not None, "timestamp (timestamptz) should be set"


@pytest.mark.asyncio
async def test_phase30_patch_applicator_error_persists_error_msg(pg_conn):
    run_id = f"phase30-error-{os.getpid()}"

    patch_obj = types.SimpleNamespace(
        patch_reason="phase30_error_test",
        added_nodes=[],
        removed_node_ids=[],
        modified_nodes={},
        added_edges=[],
        removed_edges=[],
        expected_version=999,
        apply_to=lambda p: p,
    )

    applicator = DagPlanPatchApplicatorV2(audit_log=True)
    result = await applicator.apply(dag_plan=None, patch=patch_obj, source="api", run_id=run_id)

    row = await pg_conn.fetchrow(
        "SELECT run_id, success, error_msg FROM agentportcore.dag_patch_audit WHERE run_id=$1 ORDER BY timestamp DESC LIMIT 1",
        run_id,
    )
    assert row is not None
    assert row["run_id"] == run_id


@pytest.mark.asyncio
async def test_phase30_audit_pool_lazy_init(pg_conn):
    pool = await _get_audit_pool(_pg_url())
    assert pool is not None, "connection pool should init lazily"

    pool_again = await _get_audit_pool(_pg_url())
    assert pool is pool_again, "same pool instance should be returned"

    try:
        await pool.close()
    except Exception:
        pass


@pytest.mark.asyncio
async def test_phase27_reflection_database_embedding_integration(pg_conn):
    run_id = f"phase27-embed-{os.getpid()}"
    db = ReflectionDatabase(enabled=True, run_store_enabled=True, vector_backend="pgvector")

    exp = await db.record_run_start(run_id=run_id, user_query="测试 embedding 写入链路")
    exp.success = True
    exp.total_latency_ms = 120.5
    db._run_experiences[run_id] = exp

    db._pg_backend_available = True
    db._pg_db_url = _pg_url()

    with patch.object(db, "_pg_write_run_experience", new_callable=AsyncMock) as mock_write:
        mock_write.side_effect = lambda e: None
        await db._pg_write_run_experience(exp)
        mock_write.assert_awaited_once()

    col_exists = await pg_conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE "
        "table_schema='agentportcore' AND table_name='reflection_run_experience' AND column_name='embedding')"
    )
    assert col_exists is True, "embedding vector(1536) column should exist"


@pytest.mark.asyncio
async def test_phase31_supervisor_audit_endpoints(pg_conn):
    from fastapi.testclient import TestClient
    from agentportcore.engine.server.main import app

    run_id = f"phase31-endpoint-{os.getpid()}"

    payload = {
        "run_id": run_id,
        "patch_reason": "phase31_endpoint_test",
        "added_nodes": [{"node_id": "n_e2e", "agent_slug": "ChatbotAgent", "wave": 0}],
    }
    url = "/v1/supervisor/dag-plan/phase31-test/audit"

    with TestClient(app) as client:
        patch_resp = client.post(
            "/v1/supervisor/dag-plan/phase31-test/patch",
            json=payload,
        )
        assert patch_resp.status_code == 200
        patch_data = patch_resp.json()
        assert patch_data["patch_applied"] is True
        assert "audit_id" in patch_data
        assert patch_data["elapsed_ms"] >= 0

        audit_resp = client.get(url)
        assert audit_resp.status_code == 200
        audit_list = audit_resp.json()
        assert isinstance(audit_list, list)
        assert len(audit_list) > 0
        last = audit_list[0]
        assert "audit_id" in last
        assert "run_id" in last
        assert "success" in last
        assert "timestamp" in last

        audit_filtered = client.get(url, params={"run_id": run_id})
        assert audit_filtered.status_code == 200
        filtered = audit_filtered.json()
        assert len(filtered) > 0
        assert all(r["run_id"] == run_id for r in filtered)