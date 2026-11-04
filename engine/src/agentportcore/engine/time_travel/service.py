from __future__ import annotations

import logging
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class TimeTravelService:
    """LangGraph 1.3+ Time Travel State Diff 服务.

    HITL审批: 直接展示两个checkpoint间的added/removed/modified
    失败分叉: 从失败checkpoint fork, diff预览改了什么

    支持 AsyncPostgresSaver checkpoint 和 LangGraph ServerRuntime API.
    """

    def __init__(self, checkpointer: Any | None = None, langgraph_client: Any | None = None) -> None:
        self.checkpointer = checkpointer
        self.client = langgraph_client

    async def get_history_with_diff(
        self,
        thread_id: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """LangGraph官方API: get_history with_state_diff=True."""
        if self.client is not None:
            try:
                history = await self.client.threads.get_history(thread_id, limit=limit)
                return history
            except Exception as exc:
                logger.warning(f"[TimeTravel] langgraph_client history failed: {exc}")

        if self.checkpointer is not None:
            try:
                history = await self.checkpointer.list(
                    {"configurable": {"thread_id": thread_id}},
                    limit=limit,
                )
                return list(history)
            except Exception as exc:
                logger.warning(f"[TimeTravel] checkpointer list failed: {exc}")

        return []

    async def get_state_diff(
        self,
        thread_id: str,
        checkpoint_id_a: str,
        checkpoint_id_b: str,
    ) -> dict[str, Any]:
        """比较两个checkpoint之间的差异."""
        state_a = await self._get_checkpoint_state(thread_id, checkpoint_id_a)
        state_b = await self._get_checkpoint_state(thread_id, checkpoint_id_b)
        return self._compute_diff(state_a, state_b)

    async def _get_checkpoint_state(
        self, thread_id: str, checkpoint_id: str
    ) -> dict[str, Any] | None:
        if self.checkpointer is not None:
            try:
                checkpoint = await self.checkpointer.get_tuple(
                    {"configurable": {"thread_id": thread_id}},
                    checkpoint_id=checkpoint_id,
                )
                if checkpoint is not None and hasattr(checkpoint, "checkpoint"):
                    return dict(checkpoint.checkpoint)
                if isinstance(checkpoint, dict):
                    return checkpoint
            except Exception as exc:
                logger.debug(f"[TimeTravel] checkpoint get failed: {exc}")

        if self.client is not None:
            try:
                state = await self.client.threads.get_state(
                    thread_id, checkpoint_id=checkpoint_id
                )
                if isinstance(state, dict):
                    return state.get("values") or state
            except Exception as exc:
                logger.debug(f"[TimeTravel] langgraph_client state get failed: {exc}")

        return None

    def _compute_diff(
        self, old: dict[str, Any] | None, new: dict[str, Any] | None
    ) -> dict[str, Any]:
        diff: dict[str, Any] = {"added": [], "removed": [], "modified": []}
        old_keys = set(old.keys()) if old else set()
        new_keys = set(new.keys()) if new else set()

        for k in new_keys - old_keys:
            diff["added"].append({"key": k, "value": new[k]})
        for k in old_keys - new_keys:
            diff["removed"].append({"key": k, "value": old[k]})
        for k in old_keys & new_keys:
            if old[k] != new[k]:
                diff["modified"].append({
                    "key": k,
                    "old_value": old[k],
                    "new_value": new[k],
                })
        return diff

    async def fork_from_checkpoint(
        self,
        thread_id: str,
        checkpoint_id: str,
        modifications: dict[str, Any] | None = None,
    ) -> str | None:
        """从指定checkpoint分叉 + 修改state → 新thread_id.

        用于 HITL审批失败后人工介入修改状态重新执行.
        """
        if self.client is not None:
            try:
                new_thread = await self.client.threads.create()
                new_thread_id = new_thread["thread_id"] if isinstance(new_thread, dict) else str(new_thread)
                if modifications:
                    await self.client.threads.update_state(
                        new_thread_id,
                        modifications,
                        checkpoint_id=checkpoint_id,
                    )
                return new_thread_id
            except Exception as exc:
                logger.warning(f"[TimeTravel] fork via langgraph_client failed: {exc}")

        logger.warning("[TimeTravel] fork requires langgraph_client")
        return None

    async def hitl_time_travel(
        self,
        thread_id: str,
        checkpoint_id: str,
        auto_fork: bool = True,
    ) -> dict[str, Any]:
        """HITL 时间旅行: 展示历史 + 可选自动分叉."""
        history = await self.get_history_with_diff(thread_id)
        result: dict[str, Any] = {
            "thread_id": thread_id,
            "checkpoint_id": checkpoint_id,
            "history_count": len(history),
            "history": history[:10],
        }

        if auto_fork and self.client is not None:
            try:
                new_thread_id = await self.fork_from_checkpoint(thread_id, checkpoint_id)
                result["forked_thread_id"] = new_thread_id
            except Exception as exc:
                logger.warning(f"[TimeTravel] auto_fork failed: {exc}")

        return result