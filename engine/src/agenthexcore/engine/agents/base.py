from __future__ import annotations

import asyncio
import hashlib
import json
from abc import abstractmethod
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from langgraph.graph.state import CompiledStateGraph


async def _compute_config_hash(context: dict) -> str:
    normalized = json.dumps(context, sort_keys=True, default=str)
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


class GraphRegistry:
    """Graph 注册中心 — 按 (agent_id, config_hash) 缓存 CompiledStateGraph。"""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, str], CompiledStateGraph] = {}
        self._lock: asyncio.Lock = asyncio.Lock()
        self._hits: int = 0
        self._misses: int = 0

    @staticmethod
    def compute_key(agent_slug: str, context: dict[str, Any]) -> str:
        normalized = {
            "slug": agent_slug,
            "system_prompt": context.get("system_prompt", ""),
            "tools_count": len(context.get("tools", [])),
            "model": context.get("model", ""),
            "temperature": context.get("temperature"),
        }
        serialized = json.dumps(normalized, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode()).hexdigest()[:16]

    async def get_or_create(
        self,
        agent_id: str,
        context_hash: str,
        builder: Callable[[], Awaitable[CompiledStateGraph]],
    ) -> CompiledStateGraph:
        cache_key = (agent_id, context_hash)
        cached = self._cache.get(cache_key)
        if cached is not None:
            self._hits += 1
            return cached
        self._misses += 1

        async with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached
            graph = await builder()
            self._cache[cache_key] = graph
            return graph

    async def get_or_build(
        self,
        agent_slug: str,
        context: dict[str, Any],
        build_fn: Callable[[dict[str, Any]], Awaitable[CompiledStateGraph]],
    ) -> CompiledStateGraph:
        context_hash = self.compute_key(agent_slug, context)
        return await self.get_or_create(
            agent_id=agent_slug,
            context_hash=context_hash,
            builder=lambda: build_fn(context),
        )

    def invalidate(self, agent_id: str | None = None) -> None:
        if agent_id is None:
            count = len(self._cache)
            self._cache.clear()
            logger.info(f"GraphRegistry: cleared all {count} cached graphs")
        else:
            self._cache = {k: v for k, v in self._cache.items() if k[0] != agent_id}
            logger.info(f"GraphRegistry: cleared cached graphs for agent={agent_id}")

    def stats(self) -> dict:
        return {
            "total_cached": len(self._cache),
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": round(self._hits / max(self._hits + self._misses, 1), 4),
        }


graph_registry = GraphRegistry()


class BaseAgent:
    name: str = "base_agent"
    description: str = "base_agent"
    capabilities: list[str] = []

    def __init__(self, **kwargs):
        self._graph_cache: CompiledStateGraph | None = None

    @property
    def id(self) -> str:
        return self.__class__.__name__

    async def get_info(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "capabilities": self.capabilities,
        }

    @abstractmethod
    async def _build_graph(self, context: dict) -> CompiledStateGraph:
        pass

    async def get_graph(self, context: dict | None = None, **kwargs) -> CompiledStateGraph:
        context = context or {}
        context_hash = await _compute_config_hash(context)
        return await graph_registry.get_or_create(
            agent_id=self.id,
            context_hash=context_hash,
            builder=lambda: self._build_graph(context),
        )

    def reload_graph(self) -> None:
        self._graph_cache = None
        graph_registry.invalidate(self.id)
