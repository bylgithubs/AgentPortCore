from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.planning.task_progress_store import TaskProgressStore


class FakeItem:
    def __init__(self, key: str, value: Any):
        self.key = key
        self.value = value


class FakeStore:
    def __init__(self):
        self._data: dict[tuple, dict[str, Any]] = {}
        self.aput = AsyncMock(side_effect=self._aput)
        self.aget = AsyncMock(side_effect=self._aget)
        self.adelete = AsyncMock(side_effect=self._adelete)

    async def _aput(self, namespace, key, value):
        self._data.setdefault(namespace, {})[key] = value

    async def _aget(self, namespace, key):
        ns = self._data.get(namespace, {})
        if key in ns:
            return FakeItem(key, ns[key])
        return None

    async def _adelete(self, namespace, key):
        ns = self._data.get(namespace, {})
        ns.pop(key, None)

    async def alist(self, namespace):
        for key, value in self._data.get(namespace, {}).items():
            yield FakeItem(key, value)


@pytest.fixture
def store() -> FakeStore:
    return FakeStore()


@pytest.fixture
def progress_store(store: FakeStore) -> TaskProgressStore:
    return TaskProgressStore(store=store)


class TestTaskProgressStore:
    @pytest.mark.asyncio
    async def test_save_and_get_task_progress(self, progress_store: TaskProgressStore, store: FakeStore):
        await progress_store.save_task_progress("thread1", "task1", {"output": "done"}, status="completed")
        result = await progress_store.get_task_progress("thread1", "task1")
        assert result is not None
        assert result["task_id"] == "task1"
        assert result["result"] == {"output": "done"}
        assert result["status"] == "completed"

    @pytest.mark.asyncio
    async def test_get_task_progress_returns_none_when_missing(self, progress_store: TaskProgressStore):
        result = await progress_store.get_task_progress("thread1", "nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_get_completed_tasks_filters_by_status(self, progress_store: TaskProgressStore, store: FakeStore):
        await progress_store.save_task_progress("t1", "task1", "r1", status="completed")
        await progress_store.save_task_progress("t1", "task2", "r2", status="failed")
        await progress_store.save_task_progress("t1", "task3", "r3", status="completed")
        completed = await progress_store.get_completed_tasks("t1")
        assert set(completed) == {"task1", "task3"}

    @pytest.mark.asyncio
    async def test_list_task_results_returns_all_results(self, progress_store: TaskProgressStore, store: FakeStore):
        await progress_store.save_task_progress("t1", "task1", "result1")
        await progress_store.save_task_progress("t1", "task2", "result2")
        results = await progress_store.list_task_results("t1")
        assert results == {"task1": "result1", "task2": "result2"}

    @pytest.mark.asyncio
    async def test_clear_namespace_removes_all_items(self, progress_store: TaskProgressStore, store: FakeStore):
        await progress_store.save_task_progress("t1", "task1", "r1")
        await progress_store.save_task_progress("t1", "task2", "r2")
        await progress_store.clear_namespace("t1")
        assert await progress_store.get_task_progress("t1", "task1") is None
        assert await progress_store.get_task_progress("t1", "task2") is None


class TestTaskProgressStoreNoStore:
    @pytest.fixture(autouse=True)
    def no_store(self):
        with patch("agentportcore.engine.planning.store_factory.create_store", return_value=None):
            yield

    @pytest.mark.asyncio
    async def test_save_skips_when_no_store(self):
        ps = TaskProgressStore(store=None)
        await ps.save_task_progress("t1", "task1", "r1")

    @pytest.mark.asyncio
    async def test_get_returns_none_when_no_store(self):
        ps = TaskProgressStore(store=None)
        assert await ps.get_task_progress("t1", "task1") is None

    @pytest.mark.asyncio
    async def test_get_completed_returns_empty_when_no_store(self):
        ps = TaskProgressStore(store=None)
        assert await ps.get_completed_tasks("t1") == []

    @pytest.mark.asyncio
    async def test_list_results_returns_empty_when_no_store(self):
        ps = TaskProgressStore(store=None)
        assert await ps.list_task_results("t1") == {}

    @pytest.mark.asyncio
    async def test_clear_noop_when_no_store(self):
        ps = TaskProgressStore(store=None)
        await ps.clear_namespace("t1")


class TestTaskProgressStoreErrors:
    @pytest.mark.asyncio
    async def test_save_handles_store_exception(self):
        bad_store = MagicMock()
        bad_store.aput = AsyncMock(side_effect=RuntimeError("db down"))
        ps = TaskProgressStore(store=bad_store)
        await ps.save_task_progress("t1", "task1", "r1")

    @pytest.mark.asyncio
    async def test_get_handles_store_exception(self):
        bad_store = MagicMock()
        bad_store.aget = AsyncMock(side_effect=RuntimeError("db down"))
        ps = TaskProgressStore(store=bad_store)
        assert await ps.get_task_progress("t1", "task1") is None

    @pytest.mark.asyncio
    async def test_get_completed_handles_exception(self):
        async def _raise():
            raise RuntimeError("db down")
            yield

        bad_store = MagicMock()
        bad_store.alist = lambda **kw: _raise()
        ps = TaskProgressStore(store=bad_store)
        assert await ps.get_completed_tasks("t1") == []

    def test_namespace_includes_prefix(self):
        ps = TaskProgressStore(store=MagicMock())
        ns = ps._namespace("thread123")
        assert ns == ("task_progress", "thread123")