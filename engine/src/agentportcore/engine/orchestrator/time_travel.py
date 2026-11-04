from __future__ import annotations

import logging
from typing import Any, Optional

from loguru import logger

logger = logging.getLogger(__name__)


class TimeTravelService:
    """TimeTravelService — LangGraph 1.3+ Time Travel (实施方案5.5).

    功能:
      - get_history_with_diff: get_history with_state_diff API
      - get_state_diff: 比较两个checkpoint间的 added/removed/modified
      - fork_from_checkpoint: 从指定checkpoint分叉 + 修改state → 新thread_id

    LangGraph Client 可选注入, 默认延迟初始化.
    """

    def __init__(self, langgraph_client: Any | None = None) -> None:
        self._client = langgraph_client
        self._client_initialized = langgraph_client is not None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from langgraph_sdk import get_client
            self._client = get_client()
            self._client_initialized = True
            return self._client
        except Exception as exc:
            raise RuntimeError(
                "TimeTravelService requires langgraph_sdk. "
                "pip install langgraph-sdk"
            ) from exc

    async def get_history_with_diff(
        self, thread_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """LangGraph官方API: get_history with_state_diff=True."""
        client = self._get_client()
        try:
            history = await client.threads.get_history(thread_id, limit=limit)
            return list(history) if history else []
        except Exception as exc:
            logger.warning(f"[TimeTravel] get_history failed: {exc}")
            return []

    async def get_state_diff(
        self, thread_id: str, checkpoint_id_a: str, checkpoint_id_b: str
    ) -> dict[str, Any]:
        """比较两个checkpoint之间的差异."""
        client = self._get_client()
        try:
            history = await client.threads.get_history(thread_id)
            state_a = None
            state_b = None
            for entry in (history or []):
                if entry.get("checkpoint_id") == checkpoint_id_a:
                    state_a = entry.get("values")
                if entry.get("checkpoint_id") == checkpoint_id_b:
                    state_b = entry.get("values")
            return self._compute_diff(state_a, state_b)
        except Exception as exc:
            logger.warning(f"[TimeTravel] get_state_diff failed: {exc}")
            return self._compute_diff(None, None)

    def _compute_diff(
        self, old: Optional[dict[str, Any]], new: Optional[dict[str, Any]]
    ) -> dict[str, Any]:
        diff: dict[str, list[dict[str, Any]]] = {"added": [], "removed": [], "modified": []}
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
        modifications: dict[str, Any],
    ) -> str:
        """从指定checkpoint分叉 + 修改state → 新thread_id."""
        client = self._get_client()
        try:
            new_thread = await client.threads.create()
            await client.threads.update_state(
                new_thread["thread_id"],
                modifications,
                checkpoint_id=checkpoint_id,
            )
            logger.info(
                f"[TimeTravel] forked {thread_id}@{checkpoint_id} → {new_thread['thread_id']}"
            )
            return new_thread["thread_id"]
        except Exception as exc:
            logger.warning(f"[TimeTravel] fork failed: {exc}")
            raise

    async def get_checkpoint_history_via_saver(
        self,
        thread_id: str,
        checkpointer: Any,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """备选: 直接通过 AsyncPostgresSaver 获取checkpoint历史."""
        results: list[dict[str, Any]] = []
        try:
            async for checkpoint in checkpointer.aget_history(
                {"configurable": {"thread_id": thread_id}}, limit=limit
            ):
                config = checkpoint.config.get("configurable", {}) if hasattr(checkpoint, "config") else {}
                results.append({
                    "checkpoint_id": config.get("checkpoint_id", ""),
                    "state": checkpoint.state if hasattr(checkpoint, "state") else {},
                    "metadata": checkpoint.metadata if hasattr(checkpoint, "metadata") else {},
                })
        except Exception as exc:
            logger.warning(f"[TimeTravel] get_checkpoint_history_via_saver failed: {exc}")
        return results