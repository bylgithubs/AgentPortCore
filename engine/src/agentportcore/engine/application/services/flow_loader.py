"""Phase 2 (Workflow-Led): FlowLoader — 运行时动态加载 FlowDefinition.

从 PG 按 flow_id + version 动态加载，带 LRU 缓存 + 显式失效（热更新）。
"""
from __future__ import annotations

from collections import OrderedDict
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.flow import FlowDefinition


class FlowLoader:
    """从仓库动态加载 FlowDefinition，带 LRU 缓存 + 版本失效."""

    def __init__(self, maxsize: int = 256) -> None:
        self._cache: OrderedDict[tuple[str, str | None], FlowDefinition] = OrderedDict()
        self._maxsize = maxsize

    async def load(self, flow_id: str, version: str | None = None) -> FlowDefinition:
        from agentportcore.engine.infrastructure.postgres.flow_repository import (
            dict_to_flow,
            get_flow_repository,
        )

        key = (flow_id, version)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached

        repo = get_flow_repository()
        data = await repo.get(flow_id, version)
        if data is None:
            raise ValueError(f"flow {flow_id}@{version} not found or not published")

        flow = dict_to_flow(data)
        if len(self._cache) >= self._maxsize:
            self._cache.popitem(last=False)
        self._cache[key] = flow
        logger.debug(f"[FlowLoader] loaded flow={flow_id} version={flow.version} (cache miss)")
        return flow

    async def publish(self, flow_id: str, version: str | None = None) -> bool:
        """发布 flow 并失效缓存 (热更新)."""
        from agentportcore.engine.infrastructure.postgres.flow_repository import get_flow_repository

        repo = get_flow_repository()
        ok = await repo.publish(flow_id, version)
        if ok:
            self.invalidate(flow_id, version)
            logger.info(f"[FlowLoader] published flow={flow_id} version={version}, cache invalidated")
        return ok

    def invalidate(self, flow_id: str, version: str | None = None) -> None:
        if version is not None:
            self._cache.pop((flow_id, version), None)
            return
        for key in list(self._cache):
            if key[0] == flow_id:
                self._cache.pop(key, None)

    def clear(self) -> None:
        self._cache.clear()


flow_loader = FlowLoader()
