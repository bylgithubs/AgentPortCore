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


class GraphRegistryBackend:
    """集群共享 GraphRegistry 缓存后端 — 可替换为 Redis/PG 实现。

    默认是进程内 dict（单 worker），多 worker 部署时注入 Redis 或 PostgreSQL 后端，
    通过 invalidate_key/invalidate_agent 跨节点同步失效。

    注意: Graph 对象本身是 Python 实例（不可序列化跨进程），
    backend 只负责 **缓存键的失效通知**，graph 实例仍在各 worker 本地缓存。
    """

    async def invalidate_key(self, agent_id: str, context_hash: str) -> None: ...

    async def invalidate_agent(self, agent_id: str) -> None: ...

    async def invalidate_all(self) -> None: ...


class _InMemoryBackend(GraphRegistryBackend):
    async def invalidate_key(self, agent_id: str, context_hash: str) -> None: pass
    async def invalidate_agent(self, agent_id: str) -> None: pass
    async def invalidate_all(self) -> None: pass


async def _compute_config_hash(context: dict) -> str:
    normalized = json.dumps(context, sort_keys=True, default=str)
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


class GraphRegistry:
    """Graph 注册中心 — 按 (agent_id, config_hash) 缓存 CompiledStateGraph。

    backend 注入 GraphRegistryBackend 可实现多 worker 集群缓存失效同步。
    Graph 实例本身是本地 Python 对象，只在本地 worker 复用；backend 负责跨节点通知失效。
    """

    def __init__(self, backend: GraphRegistryBackend | None = None) -> None:
        self._cache: dict[tuple[str, str], CompiledStateGraph] = {}
        self._lock: asyncio.Lock = asyncio.Lock()
        self._hits: int = 0
        self._misses: int = 0
        self._backend = backend or _InMemoryBackend()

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

    async def invalidate(
        self,
        agent_id: str | None = None,
        context_hash: str | None = None,
    ) -> None:
        if agent_id is None and context_hash is None:
            count = len(self._cache)
            self._cache.clear()
            await self._backend.invalidate_all()
            logger.info(f"GraphRegistry: cleared all {count} cached graphs (backend_invalidate_all)")
            return

        if context_hash is not None:
            self._cache.pop((agent_id or "*", context_hash), None)
            if agent_id:
                await self._backend.invalidate_key(agent_id, context_hash)
            logger.info(f"GraphRegistry: cleared graph agent={agent_id} hash={context_hash}")
            return

        self._cache = {k: v for k, v in self._cache.items() if k[0] != agent_id}
        await self._backend.invalidate_agent(agent_id)
        logger.info(f"GraphRegistry: cleared cached graphs for agent={agent_id} (backend_invalidate_agent)")

    def stats(self) -> dict:
        return {
            "total_cached": len(self._cache),
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": round(self._hits / max(self._hits + self._misses, 1), 4),
            "backend": type(self._backend).__name__,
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

    async def reload_graph(self) -> None:
        self._graph_cache = None
        await graph_registry.invalidate(self.id)
