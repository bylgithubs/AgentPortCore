from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentportcore.engine.infrastructure.federation.remote_registry import (
    DiscoveredAgent,
    RemoteAgentRegistry,
    registry,
)
from loguru import logger


@dataclass
class FederationStats:
    enabled: bool
    endpoints_configured: int
    agents_discovered: int
    agents_available: int
    remote_calls_total: int = 0
    remote_calls_failed: int = 0


class FederationGateway:
    """Federation 统一入口。"""

    def __init__(self) -> None:
        self._registry = registry
        self._calls_total = 0
        self._calls_failed = 0

    @property
    def registry(self) -> RemoteAgentRegistry:
        return self._registry

    @property
    def enabled(self) -> bool:
        return self._registry.enabled

    async def start(self) -> None:
        await self._registry.start()
        if self._registry.enabled:
            await self._registry.discover_once()
            logger.info("FederationGateway started with {} remote agents", self._registry.agent_count)

    async def stop(self) -> None:
        await self._registry.stop()

    def list_agents(self, *, available_only: bool = True) -> list[DiscoveredAgent]:
        return self._registry.list_agents(available_only=available_only)

    def get_agent(self, agent_id: str) -> DiscoveredAgent | None:
        return self._registry.get_agent(agent_id)

    def list_nodes(self) -> list[dict[str, Any]]:
        return self._registry.list_nodes()

    def add_node(
        self, node_id: str, endpoint: str, name: str | None = None, api_key: str | None = None
    ) -> dict[str, Any]:
        return self._registry.add_node(node_id, endpoint, name=name, api_key=api_key)

    def remove_node(self, node_id: str) -> bool:
        return self._registry.remove_node(node_id)

    async def discover(self) -> dict[str, int]:
        return await self._registry.discover_once()

    async def invoke(
        self,
        agent_id: str,
        query: str | None = None,
        *,
        messages: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        timeout_ms: int = 60_000,
    ) -> dict[str, Any]:
        self._calls_total += 1
        result = await self._registry.invoke(agent_id, query, messages=messages, context=context, timeout_ms=timeout_ms)
        if not result.get("success"):
            self._calls_failed += 1
        return result

    def stats(self) -> FederationStats:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        agents = self._registry.list_agents(available_only=False)
        return FederationStats(
            enabled=self._registry.enabled,
            endpoints_configured=len(s.federation_endpoints),
            agents_discovered=len(agents),
            agents_available=sum(1 for a in agents if a.is_available),
            remote_calls_total=self._calls_total,
            remote_calls_failed=self._calls_failed,
        )


gateway = FederationGateway()
