from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from agentportcore.engine.infrastructure.authz import audit as audit_mod
from agentportcore.engine.infrastructure.authz.audit import reason_to_layer


def _run_coro(coro, **kwargs):
    return asyncio.ensure_future(coro)


@pytest.mark.asyncio
async def test_reason_to_layer_mapping():
    assert reason_to_layer("unknown_user") == "rbac"
    assert reason_to_layer("rebac_denied") == "rebac"
    assert reason_to_layer("abac_denied") == "abac"
    assert reason_to_layer("spicedb_unavailable") == "infra"
    assert reason_to_layer("anything_else") == "rebac"
    assert reason_to_layer(None) == "rebac"


@pytest.mark.asyncio
async def test_record_authz_deny_persists_with_layer():
    with patch(
        "agentportcore.engine.infrastructure.postgres.audit_repository.AuditRepository.insert",
        new_callable=AsyncMock,
    ) as mock_insert, patch(
        "agentportcore.engine.infrastructure.asyncio_utils.safe_create_task",
        side_effect=_run_coro,
    ):
        audit_mod.record_authz_deny(
            resource_type="project", resource_id="p1", uid="u1", action="view",
            tenant_id="t1", layer="rebac", reason="rebac_denied",
        )
        for _ in range(3):
            await asyncio.sleep(0)
    assert mock_insert.called
    kw = mock_insert.call_args.kwargs
    assert kw["event_type"] == "authz.deny"
    assert kw["result"] == "deny"
    assert kw["layer"] == "rebac"
    assert kw["uid"] == "u1"
    assert kw["tenant_id"] == "t1"
    assert kw["resource_type"] == "project"
    assert kw["metadata"]["reason"] == "rebac_denied"


@pytest.mark.asyncio
async def test_record_authz_grant_and_revoke_persist():
    with patch(
        "agentportcore.engine.infrastructure.postgres.audit_repository.AuditRepository.insert",
        new_callable=AsyncMock,
    ) as mock_insert, patch(
        "agentportcore.engine.infrastructure.asyncio_utils.safe_create_task",
        side_effect=_run_coro,
    ):
        audit_mod.record_authz_grant(
            resource_type="project", resource_id="p1", subject_type="user",
            subject_id="u2", role="member", tenant_id="t1", operator="op",
        )
        audit_mod.record_authz_revoke(
            resource_type="project", resource_id="p1", subject_type="user",
            subject_id="u2", operator="op",
        )
        for _ in range(3):
            await asyncio.sleep(0)
    calls = [c.kwargs for c in mock_insert.call_args_list]
    events = {(c["event_type"], c["result"]) for c in calls}
    assert ("authz.grant", "allow") in events
    assert ("authz.revoke", "allow") in events


@pytest.mark.asyncio
async def test_record_login_persists_success_and_failure():
    with patch(
        "agentportcore.engine.infrastructure.postgres.audit_repository.AuditRepository.insert",
        new_callable=AsyncMock,
    ) as mock_insert, patch(
        "agentportcore.engine.infrastructure.asyncio_utils.safe_create_task",
        side_effect=_run_coro,
    ):
        audit_mod.record_login(identifier="alice", tenant_id="t1", success=True, uid="u1", client_ip="1.2.3.4")
        audit_mod.record_login(identifier="bob", tenant_id="t1", success=False, reason="bad_pw", client_ip="5.6.7.8")
        for _ in range(3):
            await asyncio.sleep(0)
    calls = [c.kwargs for c in mock_insert.call_args_list]
    success = next(c for c in calls if c["result"] == "success")
    failure = next(c for c in calls if c["result"] == "failure")
    assert success["event_type"] == "auth.login"
    assert success["ip"] == "1.2.3.4"
    assert success["uid"] == "u1"
    assert failure["ip"] == "5.6.7.8"
    assert failure["metadata"]["reason"] == "bad_pw"


def test_persist_db_fail_open_when_no_loop():
    """无运行事件循环时 safe_create_task 返回 None, 不应抛异常."""
    assert audit_mod._persist_db("noop") is None