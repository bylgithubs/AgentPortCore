from __future__ import annotations

import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class TaskProgressStore:
    """任务进度存储 — LangGraph Store 协同记忆 (实施方案阶段3).

    职责:
      - save_task_progress: 单任务执行结果持久化到 Store
      - get_task_progress: 从 Store 读取任务进度 (断点续跑)
      - get_completed_tasks: 获取已完成任务列表 (跳过已执行任务)
      - list_task_results: 获取所有中间结果 (跨 Agent 共享)
      - clear_namespace: 清理任务进度

    复用:
      - PostgresStore / InMemoryStore (LangGraph 官方)
    """

    NAMESPACE_PREFIX = ("task_progress",)

    def __init__(self, store: Any | None = None) -> None:
        self._store = store

    @property
    def store(self) -> Any | None:
        if self._store is not None:
            return self._store
        try:
            from agentportcore.engine.planning.store_factory import create_store

            self._store = create_store()
            return self._store
        except Exception:
            return None

    def _namespace(self, thread_id: str) -> tuple[str, ...]:
        return (*self.NAMESPACE_PREFIX, thread_id)

    async def save_task_progress(
        self,
        thread_id: str,
        task_id: str,
        result: Any,
        status: str = "completed",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """保存单任务执行结果到 Store."""
        store = self.store
        if store is None:
            logger.debug("[TaskProgressStore] no store available, skipping save")
            return
        key = f"task:{task_id}"
        value = {
            "task_id": task_id,
            "result": result,
            "status": status,
            "completed_at": time.time(),
            "metadata": metadata or {},
        }
        try:
            await store.aput(
                namespace=self._namespace(thread_id),
                key=key,
                value=value,
            )
        except Exception as exc:
            logger.warning(f"[TaskProgressStore] save failed: {exc}")

    async def get_task_progress(self, thread_id: str, task_id: str) -> dict[str, Any] | None:
        """读取单任务进度 (断点续跑)."""
        store = self.store
        if store is None:
            return None
        try:
            item = await store.aget(
                namespace=self._namespace(thread_id),
                key=f"task:{task_id}",
            )
            return item.value if item is not None else None
        except Exception as exc:
            logger.warning(f"[TaskProgressStore] get failed: {exc}")
            return None

    async def _list_items(self, store: Any, namespace: tuple[str, ...]) -> list[Any]:
        """列举 namespace 下所有 item — 兼容 InMemoryStore(alist) 和 PostgresStore(asearch)."""
        if hasattr(store, "alist"):
            items = []
            async for item in store.alist(namespace=namespace):
                items.append(item)
            return items
        if hasattr(store, "asearch"):
            return await store.asearch(namespace, limit=1000)
        return []

    async def get_completed_tasks(self, thread_id: str) -> list[str]:
        """获取已完成任务 ID 列表 (断点续跑时跳过)."""
        store = self.store
        if store is None:
            return []
        try:
            items = await self._list_items(store, self._namespace(thread_id))
            completed = []
            for item in items:
                val = item.value
                if isinstance(val, dict) and val.get("status") == "completed":
                    completed.append(val.get("task_id", ""))
            return completed
        except Exception as exc:
            logger.warning(f"[TaskProgressStore] list completed failed: {exc}")
            return []

    async def list_task_results(self, thread_id: str) -> dict[str, Any]:
        """获取所有任务结果 (跨 Agent 共享中间结果)."""
        store = self.store
        if store is None:
            return {}
        results: dict[str, Any] = {}
        try:
            items = await self._list_items(store, self._namespace(thread_id))
            for item in items:
                val = item.value
                if isinstance(val, dict):
                    tid = val.get("task_id")
                    if tid:
                        results[tid] = val.get("result")
        except Exception as exc:
            logger.warning(f"[TaskProgressStore] list results failed: {exc}")
        return results

    async def clear_namespace(self, thread_id: str) -> None:
        """清理指定线程的任务进度."""
        store = self.store
        if store is None:
            return
        try:
            items = await self._list_items(store, self._namespace(thread_id))
            for item in items:
                await store.adelete(namespace=self._namespace(thread_id), key=item.key)
        except Exception as exc:
            logger.warning(f"[TaskProgressStore] clear failed: {exc}")

    async def claim_task(self, thread_id: str, task_id: str, ttl_seconds: int = 300) -> bool:
        """分布式任务认领 — 基于 Redis SETNX 乐观锁 (防止多 Worker 重复执行).

        返回 True 表示认领成功 (本 Worker 可执行该任务),
        返回 False 表示任务已被其他 Worker 认领或执行完成.
        """
        try:
            from agentportcore.engine.infrastructure.cache.redis_cache import get_redis

            client = await get_redis()
            if client is None:
                return True

            claim_key = f"task_claim:{thread_id}:{task_id}"
            claimed = await client.set(claim_key, "1", nx=True, ex=ttl_seconds)
            return bool(claimed)
        except Exception as exc:
            logger.debug(f"[TaskProgressStore] claim_task fallback (no redis): {exc}")
            return True

    async def release_task(self, thread_id: str, task_id: str) -> None:
        """释放任务认领锁 (任务执行失败时调用, 允许其他 Worker 重试)."""
        try:
            from agentportcore.engine.infrastructure.cache.redis_cache import get_redis

            client = await get_redis()
            if client is not None:
                await client.delete(f"task_claim:{thread_id}:{task_id}")
        except Exception as exc:
            logger.debug(f"[TaskProgressStore] release_task failed: {exc}")


__all__ = ["TaskProgressStore"]
