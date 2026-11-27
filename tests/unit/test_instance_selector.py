from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest


def _mock_adapter(monkeypatch, grants_by_instance):
    from agentportcore.engine.infrastructure.postgres import permission_adapter

    async def _list_permissions(resource_type, resource_id, **_):
        return grants_by_instance.get(resource_id, [])

    adapter = MagicMock()
    adapter.list_permissions = AsyncMock(side_effect=_list_permissions)
    monkeypatch.setattr(permission_adapter, "get_permission_adapter", lambda: adapter)
    return adapter


class TestDeriveScopesPortRouting:
    """7.5.4: agent_instance 可见范围推导必须走 PermissionPort，不再直连 ResourcePermission 表。"""

    @pytest.mark.asyncio
    async def test_tenant_grant_yields_tenant_scope(self, monkeypatch):
        _mock_adapter(monkeypatch, {"i1": [{"subject_type": "tenant", "subject_id": "t1"}]})
        from agentportcore.engine.agents.instance_selector import _derive_scopes

        scopes = await _derive_scopes(["i1"], tenant_id="t1", department_id="d1")
        assert scopes == {"i1": "tenant"}

    @pytest.mark.asyncio
    async def test_department_grant_yields_department_scope(self, monkeypatch):
        _mock_adapter(monkeypatch, {"i1": [{"subject_type": "department", "subject_id": "d1"}]})
        from agentportcore.engine.agents.instance_selector import _derive_scopes

        scopes = await _derive_scopes(["i1"], tenant_id="t1", department_id="d1")
        assert scopes == {"i1": "department"}

    @pytest.mark.asyncio
    async def test_tenant_takes_precedence_over_department(self, monkeypatch):
        _mock_adapter(
            monkeypatch,
            {
                "i1": [
                    {"subject_type": "department", "subject_id": "d1"},
                    {"subject_type": "tenant", "subject_id": "t1"},
                ]
            },
        )
        from agentportcore.engine.agents.instance_selector import _derive_scopes

        scopes = await _derive_scopes(["i1"], tenant_id="t1", department_id="d1")
        assert scopes == {"i1": "tenant"}

    @pytest.mark.asyncio
    async def test_mismatched_subject_stays_private(self, monkeypatch):
        _mock_adapter(
            monkeypatch,
            {
                "i1": [
                    {"subject_type": "department", "subject_id": "other-dept"},
                    {"subject_type": "tenant", "subject_id": "other-tenant"},
                ]
            },
        )
        from agentportcore.engine.agents.instance_selector import _derive_scopes

        scopes = await _derive_scopes(["i1"], tenant_id="t1", department_id="d1")
        assert scopes == {"i1": "private"}

    @pytest.mark.asyncio
    async def test_no_grants_yields_private(self, monkeypatch):
        _mock_adapter(monkeypatch, {"i1": []})
        from agentportcore.engine.agents.instance_selector import _derive_scopes

        scopes = await _derive_scopes(["i1"], tenant_id="t1", department_id="d1")
        assert scopes == {"i1": "private"}

    @pytest.mark.asyncio
    async def test_empty_instances_returns_empty_and_does_not_call_port(self, monkeypatch):
        adapter = _mock_adapter(monkeypatch, {})
        from agentportcore.engine.agents.instance_selector import _derive_scopes

        scopes = await _derive_scopes([], tenant_id="t1", department_id="d1")
        assert scopes == {}
        adapter.list_permissions.assert_not_called()
