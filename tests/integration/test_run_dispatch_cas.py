"""CAS Run 调度链路集成测试

核心价值：
  - 验证 DictRunRepository fake 在多 worker 竞态下正确（模拟 Postgres 的 CAS UPDATE 语义）
  - 覆盖 save → find_queued → acquire_lease → update_status → cancel_run 完整调度链路
  - 这是 Port-Adapter 合约验证之后的"Port 协作验证"层

参考 AgentOrch tests/integration/test_run_dispatch_cas.py
"""

from __future__ import annotations

import asyncio

import pytest

from .fakes import DictRunRepository


@pytest.fixture
def repo() -> DictRunRepository:
    return DictRunRepository()


RUN_ID = "run-cas-test-001"


async def _seed_queued_run(repo: DictRunRepository, run_id: str = RUN_ID) -> None:
    await repo.save(
        {
            "id": run_id,
            "uid": "test-user",
            "agent_slug": "chatbot",
            "status": "queued",
            "run_type": "chat",
            "input_payload": {"message": "hello"},
            "plan_type": "simple_chat",
        }
    )


class TestCasSingleWorker:
    @pytest.mark.asyncio
    async def test_lease_acquired_by_single_worker(self, repo) -> None:
        await _seed_queued_run(repo)
        ok = await repo.acquire_lease(RUN_ID, "worker-a")
        assert ok is True
        queued = await repo.find_queued(10)
        assert RUN_ID not in [r["id"] for r in queued]

    @pytest.mark.asyncio
    async def test_lease_not_reacquired_after_running(self, repo) -> None:
        await _seed_queued_run(repo)
        await repo.acquire_lease(RUN_ID, "worker-a")
        ok = await repo.acquire_lease(RUN_ID, "worker-a")
        assert ok is False

    @pytest.mark.asyncio
    async def test_update_status_after_lease(self, repo) -> None:
        await _seed_queued_run(repo)
        await repo.acquire_lease(RUN_ID, "worker-a")
        await repo.update_status(RUN_ID, "completed")
        queued = await repo.find_queued(10)
        assert queued == []

    @pytest.mark.asyncio
    async def test_cancel_queued_run(self, repo) -> None:
        await _seed_queued_run(repo)
        cancelled = await repo.cancel_run(RUN_ID)
        assert cancelled is True
        assert await repo.cancel_run(RUN_ID) is False


class TestCasConcurrentWorkers:
    @pytest.mark.asyncio
    async def test_concurrent_acquire_only_one_succeeds(self, repo) -> None:
        await _seed_queued_run(repo)

        async def _try(worker_id: str) -> bool:
            return await repo.acquire_lease(RUN_ID, worker_id)

        results = await asyncio.gather(_try("worker-x"), _try("worker-y"), _try("worker-z"))
        assert sum(1 for r in results if r is True) == 1
        assert sum(1 for r in results if r is False) == 2


class TestDagSessionPortIntegration:
    @pytest.mark.asyncio
    async def test_lifecycle(self) -> None:
        from agenthexcore.engine.application.orchestrator import DagNode, DagPlan

        from .fakes import DictDagSessionStore

        store = DictDagSessionStore()
        plan = DagPlan(
            nodes=[
                DagNode(node_id="a", agent_slug="r1", description="research", depends_on=[]),
                DagNode(node_id="b", agent_slug="w1", description="write", depends_on=["a"]),
            ],
            waves=[],
            complexity_level="L2",
        )

        sess = await store.create_session("thread-001", plan)
        assert sess is not None
        assert sess.dag_thread_id == "thread-001"

        await store.update_node_result("thread-001", "a", {"tokens": 100})
        retrieved = await store.get_session("thread-001")
        node_a = next(n for n in retrieved.dag_plan.nodes if n.node_id == "a")
        assert node_a.result == {"tokens": 100}

        await store.mark_node_failed("thread-001", "b", "LLM timeout")
        node_b = next(n for n in retrieved.dag_plan.nodes if n.node_id == "b")
        assert node_b.status == "failed"
        assert node_b.error == "LLM timeout"

        await store.mark_complete("thread-001", final_output="done")
        assert retrieved.status == "dag_completed"


class TestFailoverAfterWorkerCrash:
    """Worker crash 后 pending run 被其他 worker 接管（Chaos 场景）"""

    @pytest.mark.asyncio
    async def test_stale_lease_reclaimed_by_second_worker(self, repo: DictRunRepository) -> None:
        await _seed_queued_run(repo, "run-failover-001")

        w1_lease = await repo.acquire_lease("run-failover-001", worker_id="worker-1", lease_timeout_s=30)
        assert w1_lease is not None, "worker-1 should acquire lease"

        w1_run = await repo.find_by_id("run-failover-001")
        assert w1_run["owner_worker_id"] == "worker-1"
        assert w1_run["status"] == "running"

        repo._force_stale_lease("run-failover-001")

        w2_lease = await repo.acquire_lease("run-failover-001", worker_id="worker-2", lease_timeout_s=30)
        assert w2_lease is not None, "worker-2 should reclaim stale lease"

        w2_run = await repo.find_by_id("run-failover-001")
        assert w2_run["owner_worker_id"] == "worker-2"

    @pytest.mark.asyncio
    async def test_three_workers_one_crashes(self, repo: DictRunRepository) -> None:
        import concurrent.futures

        await _seed_queued_run(repo, "run-failover-002")

        lease1 = await repo.acquire_lease("run-failover-002", worker_id="worker-1", lease_timeout_s=30)
        assert lease1

        repo._force_stale_lease("run-failover-002")

        def _acquire(worker_id: str) -> bool:
            import asyncio

            return asyncio.run(repo.acquire_lease("run-failover-002", worker_id=worker_id, lease_timeout_s=30))

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_acquire, "worker-2"), pool.submit(_acquire, "worker-3")]
            results = [f.result() for f in futures]

        successes = [r for r in results if r]
        assert len(successes) == 1, f"exactly one of w2/w3 should succeed, got {len(successes)}"

        final = await repo.find_by_id("run-failover-002")
        assert final["owner_worker_id"] in ("worker-2", "worker-3")
