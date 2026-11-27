from __future__ import annotations

from unittest.mock import patch

import pytest

from agentportcore.engine.infrastructure.postgres.tenant_repository import (
    InMemoryTenantRepository,
    hash_api_key,
)


@pytest.mark.asyncio
async def test_dual_key_rotation_window():
    repo = InMemoryTenantRepository()
    tenant = await repo.get_by_id("default")
    assert tenant is not None
    primary = "old-primary-key"
    tenant.api_key_hash = hash_api_key(primary)
    await repo.save(tenant)
    assert (await repo.get_by_api_key(hash_api_key(primary))) is not None

    new_key = await repo.rotate_api_key("default")
    assert new_key and new_key != primary
    # 双 key 过渡期: 新旧均有效
    assert (await repo.get_by_api_key(hash_api_key(primary))) is not None
    assert (await repo.get_by_api_key(hash_api_key(new_key))) is not None

    await repo.promote_api_key("default")
    # promote 后旧 key 失效, 新 key 有效
    assert (await repo.get_by_api_key(hash_api_key(primary))) is None
    promoted = await repo.get_by_api_key(hash_api_key(new_key))
    assert promoted is not None
    assert promoted.api_key_hash == hash_api_key(new_key)


@pytest.mark.asyncio
async def test_rotate_unknown_tenant_raises():
    repo = InMemoryTenantRepository()
    with pytest.raises(KeyError):
        await repo.rotate_api_key("no-such-tenant")


@pytest.mark.asyncio
async def test_service_records_audit_on_rotate_and_promote():
    from agentportcore.engine.domain.stable.services import key_rotation_service as svc

    repo = InMemoryTenantRepository()
    with patch.object(svc, "tenant_repository", repo), patch(
        "agentportcore.engine.domain.stable.services.key_rotation_service.record_key_rotation"
    ) as mock_audit:
        new_key = await svc.rotate_tenant_api_key("default", "admin-uid")
        assert new_key
        await svc.promote_tenant_api_key("default", "admin-uid")
    calls = [c.kwargs for c in mock_audit.call_args_list]
    assert {c["action"] for c in calls} == {"rotate", "promote"}
    assert all(c["target"] == "tenant:default:api_key" for c in calls)
    assert all(c["actor"] == "admin-uid" for c in calls)


def test_secret_manager_port_adapter_registry():
    from agentportcore.engine.infrastructure import secret_manager as sm

    sm.reset_secret_manager()
    assert "local" in sm._ADAPTERS and "kms" in sm._ADAPTERS
    # 注册自定义适配器后 get_secret_manager 选中它
    class _Fake(sm.SecretManagerPort):
        ephemeral = False

        def __init__(self, key, env):
            pass

        def encrypt(self, p):
            return "enc:" + p

        def decrypt(self, c):
            return c[4:]

    sm.register_secret_manager_adapter("fake", _Fake)
    with patch.object(sm, "get_settings", return_value=type("S", (), {"secret_manager_impl": "fake", "secret_master_key": None, "app_env": "dev"})()):
        mgr = sm.get_secret_manager()
    assert mgr.encrypt("x") == "enc:x"
    assert isinstance(mgr, sm.SecretManagerPort)
    sm.reset_secret_manager()
    sm._ADAPTERS.pop("fake", None)