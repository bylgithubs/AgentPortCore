from __future__ import annotations

import asyncio

import pytest

from agentportcore.engine.domain.entities.tenant import Quota, Tenant
from agentportcore.engine.domain.stable.services.quota_enforcer import (
    QuotaExceededError,
    check_max_agents,
    check_max_storage_mb,
)


def _tenant(max_agents: int = 20, max_storage_mb: int = 5000) -> Tenant:
    return Tenant(tenant_id="t1", name="T1", quota=Quota(max_agents=max_agents, max_storage_mb=max_storage_mb))


def test_check_max_agents_within_limit_returns_none():
    assert check_max_agents(_tenant(max_agents=3), 0) is None
    assert check_max_agents(_tenant(max_agents=3), 2) is None


def test_check_max_agents_at_or_over_limit_returns_reason():
    reason = check_max_agents(_tenant(max_agents=2), 2)
    assert reason is not None and "agent quota exceeded" in reason
    assert check_max_agents(_tenant(max_agents=2), 5) is not None


def test_check_max_storage_mb_within_limit_returns_none():
    t = _tenant(max_storage_mb=1)
    assert check_max_storage_mb(t, 1024 * 1024) is None
    assert check_max_storage_mb(t, 0) is None


def test_check_max_storage_mb_over_limit_returns_reason():
    t = _tenant(max_storage_mb=1)
    reason = check_max_storage_mb(t, 1024 * 1024 + 1)
    assert reason is not None and "storage quota exceeded" in reason


def test_service_blocks_creation_when_max_agents_exceeded(monkeypatch):
    """7.13: service 层 create_instance 超限时 fail-close, 抛 QuotaExceededError."""
    from agentportcore.engine.application.use_cases.agent_config_service import AgentConfigService
    from agentportcore.engine.infrastructure.repo.in_memory_agent_config_instance_repo import (
        InMemoryAgentConfigInstanceRepo,
    )

    repo = InMemoryAgentConfigInstanceRepo()
    svc = AgentConfigService(instance_port=repo)

    class _FakeTenantRepo:
        async def get_by_id(self, tenant_id: str):
            return _tenant(max_agents=2)

    monkeypatch.setattr(
        "agentportcore.engine.infrastructure.postgres.tenant_repository.tenant_repository",
        _FakeTenantRepo(),
    )

    async def run():
        await svc.create_instance(manifest_slug="m", tenant_id="t1", owner_user_id="u1")
        await svc.create_instance(manifest_slug="m", tenant_id="t1", owner_user_id="u1")
        assert await repo.count_by_tenant("t1") == 2
        with pytest.raises(QuotaExceededError):
            await svc.create_instance(manifest_slug="m", tenant_id="t1", owner_user_id="u1")
        assert await repo.count_by_tenant("t1") == 2

    asyncio.run(run())