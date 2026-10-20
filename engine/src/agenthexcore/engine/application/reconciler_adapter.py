from __future__ import annotations

from typing import Any


class _FakeRunRepository:
    def __init__(self) -> None:
        self.expired = []
        self.interrupted = []
        self.marked = []

    def list_expired_leases(self, *args: Any, **kwargs: Any) -> list[Any]:
        return self.expired

    def list_interrupted(self, *args: Any, **kwargs: Any) -> list[Any]:
        return self.interrupted

    def mark_running(self, run_id: str, *args: Any, **kwargs: Any) -> None:
        self.marked.append({"run_id": run_id, "action": "terminated"})


class _FakeIngestQueue:
    def list_stuck(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []


class _FakeCheckpointStore:
    def list_unrecovered(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []


class _FakeRunRepositoryDict:
    def __init__(self, runs: list[dict]) -> None:
        self._runs = runs
        self.marked: list[dict] = []

    def list_expired_leases(self, *args: Any, **kwargs: Any) -> list[dict]:
        return self._runs

    def list_interrupted(self, *args: Any, **kwargs: Any) -> list[dict]:
        return []

    def mark_running(self, run_id: str, *args: Any, **kwargs: Any) -> None:
        self.marked.append({"run_id": run_id, "action": "terminated"})


from agenthexcore.contracts.reconciler import ReconcilerPort


class ReconcilerAdapter(ReconcilerPort):
    def __init__(self, run_repo: Any | None = None) -> None:
        from agenthexcore.engine.domain.services.unified_reconciler import UnifiedReconciler

        self._inner = UnifiedReconciler(run_repository=run_repo or _FakeRunRepository())

    async def run(self) -> dict:
        return await self._inner.run()
