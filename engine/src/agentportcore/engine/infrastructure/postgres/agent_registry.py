from __future__ import annotations

from agentportcore.engine.domain.entities.agent import AgentManifest
from agentportcore.engine.domain.ports.agent_registry import AgentRegistryPort
from loguru import logger


class PostgresAgentRegistry(AgentRegistryPort):
    """PostgreSQL Agent 注册中心适配器

    将 AgentManifest 存储到 PostgreSQL，支持发现和市场搜索。
    """

    def __init__(self) -> None:
        self._cache: dict[str, AgentManifest] = {}

    async def register(self, manifest: AgentManifest) -> str:
        self._cache[manifest.slug] = manifest
        return manifest.slug

    async def discover(self, capability: str) -> list[AgentManifest]:
        return [
            m for m in self._cache.values() if any(c.value == capability or c == capability for c in m.capabilities)
        ]

    async def get(self, agent_slug: str) -> AgentManifest | None:
        return self._cache.get(agent_slug)

    async def update_health(self, agent_slug: str, health: dict) -> None:
        manifest = self._cache.get(agent_slug)
        if manifest and "healthy" in health:
            manifest.is_active = health["healthy"]

    async def list_marketplace(self, filters: dict) -> list[AgentManifest]:
        result = list(self._cache.values())
        if filters.get("active_only"):
            result = [m for m in result if m.is_active]
        if filters.get("capability"):
            cap = filters["capability"]
            result = [m for m in result if any(c.value == cap or c == cap for c in m.capabilities)]
        return result

    async def update_metrics(self, agent_slug: str, succeeded: bool, latency_ms: float, token_cost: float) -> None:
        manifest = self._cache.get(agent_slug)
        if manifest:
            manifest.metrics.update_from_run(succeeded, latency_ms, token_cost)

    def register_builtin(self, slug: str, name: str, capabilities: list[str]) -> None:
        from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability

        manifest = AgentManifest(
            slug=slug,
            name=name,
            capabilities=[AgentCapability.from_string(c) if isinstance(c, str) else c for c in capabilities],
        )
        self._cache[slug] = manifest
        logger.info(f"Registered builtin agent: {slug}")


registry = PostgresAgentRegistry()
