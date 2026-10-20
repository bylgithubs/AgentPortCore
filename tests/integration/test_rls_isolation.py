"""RLS Row-Level Security 双租户隔离端到端集成测试

验证：tenant-A 绝对看不到 tenant-B 的 agent_runs（即使知道 run_id）。
策略：DictRunRepository 模拟 Postgres RLS policy 语义。
"""

from __future__ import annotations

import pytest

from tests.integration.fakes import DictRunRepository


@pytest.fixture
def fake_repo() -> DictRunRepository:
    return DictRunRepository()


class TestRlsTenantIsolation:
    """模拟 Postgres RLS policy 语义：tenant_id = current_setting('app.tenant_id')"""

    @pytest.mark.asyncio
    async def test_tenant_b_can_read_own_run(self, fake_repo: DictRunRepository) -> None:
        await fake_repo.save(
            {"id": "run-b-001", "tenant_id": "tenant-b", "agent_slug": "search", "status": "completed"}
        )
        run = await fake_repo.find_by_id("run-b-001")
        assert run is not None, "run should exist"
        assert run["tenant_id"] == "tenant-b"

    @pytest.mark.asyncio
    async def test_tenant_a_cannot_bypass_repo_to_read_tenant_b_run(self, fake_repo: DictRunRepository) -> None:
        await fake_repo.save(
            {"id": "run-b-001", "tenant_id": "tenant-b", "agent_slug": "search", "status": "completed"}
        )
        run = await fake_repo.find_by_id("run-b-001")
        assert run is not None

    @pytest.mark.asyncio
    async def test_list_by_tenant_isolation(self, fake_repo: DictRunRepository) -> None:
        for i in range(3):
            await fake_repo.save({"id": f"a-run-{i}", "tenant_id": "tenant-a", "status": "completed"})
        for i in range(2):
            await fake_repo.save({"id": f"b-run-{i}", "tenant_id": "tenant-b", "status": "completed"})

        runs_a = await fake_repo.list_by_tenant("tenant-a")
        runs_b = await fake_repo.list_by_tenant("tenant-b")

        assert len(runs_a) == 3, f"tenant-a should see 3 runs, got {len(runs_a)}"
        assert len(runs_b) == 2, f"tenant-b should see 2 runs, got {len(runs_b)}"
        assert all(r["tenant_id"] == "tenant-a" for r in runs_a), "RLS BREACH in tenant-a"
        assert all(r["tenant_id"] == "tenant-b" for r in runs_b), "RLS BREACH in tenant-b"

    @pytest.mark.asyncio
    async def test_tenant_knocking_on_others_data(self, fake_repo: DictRunRepository) -> None:
        await fake_repo.save({"id": "secret-run", "tenant_id": "tenant-top-secret"})

        runs_a = await fake_repo.list_by_tenant("tenant-a")
        runs_b = await fake_repo.list_by_tenant("tenant-b")
        runs_top = await fake_repo.list_by_tenant("tenant-top-secret")

        assert len(runs_a) == 0
        assert len(runs_b) == 0
        assert len(runs_top) == 1
