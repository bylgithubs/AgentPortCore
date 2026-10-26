import pytest
from agentportcore.engine.domain.stable.services.unified_reconciler import UnifiedReconciler


class _FakeRunRepo:
    def __init__(self, expired=None, interrupted=None):
        self._expired = expired or []
        self._interrupted = interrupted or []
        self.marked = []

    async def list_expired_leases(self, limit=100):
        return self._expired[:limit]

    async def list_interrupted_runs(self, limit=50):
        return self._interrupted[:limit]

    async def mark_terminal(self, run_id, status, error_type, error_message):
        self.marked.append({"run_id": run_id, "status": status, "error_type": error_type})


class _FakeLeaseMgr:
    def __init__(self):
        self.released = []

    async def release_lease(self, run_id, worker_id):
        self.released.append({"run_id": run_id, "worker_id": worker_id})


class TestUnifiedReconciler:
    @pytest.mark.asyncio
    async def test_no_deps_noop(self):
        r = UnifiedReconciler()
        summary = await r.run()
        assert summary["lease_expired"] == 0
        assert summary["checkpoint_interrupted"] == 0
        assert summary["errors"] == []

    @pytest.mark.asyncio
    async def test_lease_expired_terminated(self):
        repo = _FakeRunRepo(expired=[{"id": "run-1"}, {"id": "run-2"}])
        r = UnifiedReconciler(run_repository=repo)
        summary = await r.run()
        assert summary["lease_expired"] == 2
        assert len(repo.marked) == 2
        assert repo.marked[0]["status"] == "failed"
        assert repo.marked[0]["error_type"] == "lease_expired"

    @pytest.mark.asyncio
    async def test_interrupted_release_lease(self):
        repo = _FakeRunRepo(interrupted=[{"id": "run-3"}])
        lease = _FakeLeaseMgr()
        r = UnifiedReconciler(run_repository=repo, lease_manager=lease)
        summary = await r.run()
        assert summary["checkpoint_interrupted"] == 1
        assert len(lease.released) == 1
        assert lease.released[0]["worker_id"] == "reconciler"

    @pytest.mark.asyncio
    async def test_list_expired_with_dict_runs(self):
        repo = _FakeRunRepo(expired=[{"id": "r1"}, {"id": "r2"}, {"id": "r3"}])
        r = UnifiedReconciler(run_repository=repo)
        summary = await r.run(lease_limit=2)
        assert summary["lease_expired"] == 2

    @pytest.mark.asyncio
    async def test_expired_run_with_id_attribute(self):
        class _Run:
            def __init__(self, rid):
                self.id = rid

        repo = _FakeRunRepo(expired=[_Run("attr-run-1")])
        r = UnifiedReconciler(run_repository=repo)
        summary = await r.run()
        assert summary["lease_expired"] == 1
        assert repo.marked[0]["run_id"] == "attr-run-1"
