from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentportcore.engine.infrastructure.checkpoint.delta_checkpoint import DeltaCheckpointStore, diff_states
from langchain_core.runnables.config import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


class DeltaCheckpointDecorator(BaseCheckpointSaver):
    """装饰器模式：包装任意 LangGraph BaseCheckpointSaver，叠加增量存储 + metrics。

    相比原始 saver：
      1. 每个 checkpoint 自动计算与上一 checkpoint 的 state delta（增量 patch）
      2. delta 存入内存 DeltaCheckpointStore，支持快速恢复 replay
      3. 记录 delta_size / checkpoint_count 等 metrics
      4. 完全透明：所有原始 saver 方法委托给 inner，不影响原有行为

    用法：
        base = AsyncPostgresSaver(conn)
        await base.setup()
        saver = DeltaCheckpointDecorator(base)
        graph.compile(checkpointer=saver)
    """

    def __init__(self, inner: BaseCheckpointSaver, *, compact_every: int = 50) -> None:
        self.inner = inner
        self._delta_store = DeltaCheckpointStore(max_deltas_per_thread=compact_every * 2)
        self._compact_every = compact_every
        self._call_count = 0
        self._delta_bytes_total = 0
        self._full_bytes_total = 0

    @property
    def delta_store(self) -> DeltaCheckpointStore:
        return self._delta_store

    def stats(self) -> dict[str, Any]:
        return {
            "call_count": self._call_count,
            "delta_bytes_total": self._delta_bytes_total,
            "full_bytes_total": self._full_bytes_total,
            "compression_ratio": (
                round(self._delta_bytes_total / self._full_bytes_total, 4) if self._full_bytes_total else 0.0
            ),
            "threads_tracked": self._delta_store.thread_count(),
            "total_deltas": self._delta_store.total_deltas(),
        }

    def _extract_state(self, checkpoint: Checkpoint) -> dict[str, Any]:
        if isinstance(checkpoint, dict):
            return checkpoint.get("values", checkpoint) or {}
        return {}

    def _extract_thread_id(self, config: RunnableConfig) -> str | None:
        configurable = config.get("configurable", {}) if isinstance(config, dict) else {}
        return configurable.get("thread_id") if isinstance(configurable, dict) else None

    def _extract_checkpoint_id(self, checkpoint: Checkpoint) -> str:
        if isinstance(checkpoint, dict):
            return checkpoint.get("id", checkpoint.get("checkpoint_id", ""))
        return getattr(checkpoint, "id", getattr(checkpoint, "checkpoint_id", ""))

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: Any,
    ) -> RunnableConfig:
        thread_id = self._extract_thread_id(config)
        state = self._extract_state(checkpoint)
        checkpoint_id = self._extract_checkpoint_id(checkpoint)

        if thread_id and checkpoint_id:
            full_json = _safe_json_size(state)
            self._full_bytes_total += full_json

            prior = self._delta_store._replay_to(thread_id, "__latest__")
            delta = diff_states(prior, state)
            delta_bytes = _safe_json_size(delta)
            self._delta_bytes_total += delta_bytes

            self._delta_store.save(thread_id, checkpoint_id, state)
            self._call_count += 1

            try:
                from agentportcore.engine.infrastructure.observability.metrics import metrics

                metrics.incr("checkpoint_delta_count", labels={"thread": thread_id[:16]})
                metrics.observe("checkpoint_delta_bytes", delta_bytes)
                metrics.observe("checkpoint_full_bytes", full_json)
            except Exception:
                pass

        return await self.inner.aput(config, checkpoint, metadata, new_versions)

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: Any,
    ) -> RunnableConfig:
        thread_id = self._extract_thread_id(config)
        state = self._extract_state(checkpoint)
        checkpoint_id = self._extract_checkpoint_id(checkpoint)

        if thread_id and checkpoint_id:
            full_json = _safe_json_size(state)
            self._full_bytes_total += full_json

            prior = self._delta_store._replay_to(thread_id, "__latest__")
            delta = diff_states(prior, state)
            delta_bytes = _safe_json_size(delta)
            self._delta_bytes_total += delta_bytes

            self._delta_store.save(thread_id, checkpoint_id, state)
            self._call_count += 1

            try:
                from agentportcore.engine.infrastructure.observability.metrics import metrics

                metrics.incr("checkpoint_delta_count", labels={"thread": thread_id[:16]})
                metrics.observe("checkpoint_delta_bytes", delta_bytes)
                metrics.observe("checkpoint_full_bytes", full_json)
            except Exception:
                pass

        return self.inner.put(config, checkpoint, metadata, new_versions)

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await self.inner.aget_tuple(config)

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.inner.get_tuple(config)

    async def aget(self, config: RunnableConfig) -> Checkpoint | None:
        return await self.inner.aget(config)

    def get(self, config: RunnableConfig) -> Checkpoint | None:
        return self.inner.get(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ):
        async for item in self.inner.alist(config, filter=filter, before=before, limit=limit):
            yield item

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ):
        return self.inner.list(config, filter=filter, before=before, limit=limit)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        if hasattr(self.inner, "aput_writes"):
            await self.inner.aput_writes(config, writes, task_id, task_path)

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        if hasattr(self.inner, "put_writes"):
            self.inner.put_writes(config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        self._delta_store._threads.pop(thread_id, None)
        self._delta_store._bases.pop(thread_id, None)
        if hasattr(self.inner, "adelete_thread"):
            await self.inner.adelete_thread(thread_id)

    def delete_thread(self, thread_id: str) -> None:
        self._delta_store._threads.pop(thread_id, None)
        self._delta_store._bases.pop(thread_id, None)
        if hasattr(self.inner, "delete_thread"):
            self.inner.delete_thread(thread_id)

    async def aprune(self, thread_ids: Sequence[str], *, strategy: str = "keep_latest") -> None:
        if hasattr(self.inner, "aprune"):
            await self.inner.aprune(thread_ids, strategy=strategy)

    def prune(self, thread_ids: Sequence[str], *, strategy: str = "keep_latest") -> None:
        if hasattr(self.inner, "prune"):
            self.inner.prune(thread_ids, strategy=strategy)


def _safe_json_size(obj: Any) -> int:
    import json

    try:
        return len(json.dumps(obj, default=str).encode("utf-8"))
    except Exception:
        return 0
