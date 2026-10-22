from __future__ import annotations

import inspect
import time
from typing import Any

from agentportcore.engine.agents.base import BaseAgent
from agentportcore.engine.domain.entities.agent import AgentManifest
from agentportcore.engine.domain.ports.agent_registry import AgentRegistryPort
from loguru import logger


class AgentRegistry(AgentRegistryPort):
    """统一 Agent 注册中心 — 同时提供 sync 类注册 + async 市场发现

    职责：
    1. 运行时 Agent 类注册（sync）：register/unregister/enable/disable/get_agent
    2. AgentRegistryPort 市场发现（async）：discover/list_marketplace/get/update_metrics
    3. 两者在 register 时同步更新 _agents + _manifests
    """

    def __init__(self) -> None:
        self._agents: dict[str, type[BaseAgent]] = {}
        self._enabled: dict[str, bool] = {}
        self._metadata: dict[str, dict[str, Any]] = {}
        self._manifests: dict[str, AgentManifest] = {}

    # --- 统一 register：根据参数类型分发 ---

    def register(
        self,
        agent_cls_or_manifest: type[BaseAgent] | AgentManifest,
        *,
        agent_id: str | None = None,
        enabled: bool = True,
    ):
        """智能注册：传 type[BaseAgent] → sync 类注册；传 AgentManifest → async manifest 注册。"""
        if isinstance(agent_cls_or_manifest, AgentManifest):
            return self._register_manifest(agent_cls_or_manifest)
        if inspect.isclass(agent_cls_or_manifest) and issubclass(agent_cls_or_manifest, BaseAgent):
            return self._register_class(agent_cls_or_manifest, agent_id=agent_id, enabled=enabled)
        raise TypeError(
            f"register() expects type[BaseAgent] or AgentManifest, got {type(agent_cls_or_manifest).__name__}"
        )

    def _register_class(self, agent_cls: type[BaseAgent], *, agent_id: str | None = None, enabled: bool = True) -> str:
        aid = agent_id or agent_cls.__name__
        self._agents[aid] = agent_cls
        self._enabled[aid] = enabled
        instance = agent_cls()
        self._metadata[aid] = {
            "name": instance.name,
            "description": instance.description,
            "capabilities": list(instance.capabilities),
            "enabled": enabled,
            "registered_at": time.time(),
        }
        self._sync_manifest_from_metadata(aid, instance)
        logger.info(f"AgentRegistry: registered class agent={aid}")
        return aid

    async def _register_manifest(self, manifest: AgentManifest) -> str:
        from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability as _AC

        self._manifests[manifest.slug] = manifest
        self._metadata[manifest.slug] = {
            "name": manifest.name,
            "description": manifest.description,
            "capabilities": [(c.value if isinstance(c, _AC) else c) for c in manifest.capabilities],
            "enabled": manifest.is_active,
            "registered_at": time.time(),
        }
        self._enabled[manifest.slug] = manifest.is_active
        logger.info(f"AgentRegistry: registered manifest agent={manifest.slug}")
        return manifest.slug

    # --- sync 运行时注册接口 ---

    def unregister(self, agent_id: str) -> bool:
        if agent_id in self._agents or agent_id in self._manifests:
            self._agents.pop(agent_id, None)
            self._enabled.pop(agent_id, None)
            self._metadata.pop(agent_id, None)
            self._manifests.pop(agent_id, None)
            logger.info(f"AgentRegistry: unregistered agent={agent_id}")
            return True
        return False

    def enable(self, agent_id: str) -> bool:
        if agent_id in self._agents or agent_id in self._manifests:
            self._enabled[agent_id] = True
            manifest = self._manifests.get(agent_id)
            if manifest:
                manifest.is_active = True
            return True
        return False

    def disable(self, agent_id: str) -> bool:
        if agent_id in self._agents or agent_id in self._manifests:
            self._enabled[agent_id] = False
            manifest = self._manifests.get(agent_id)
            if manifest:
                manifest.is_active = False
            return True
        return False

    def get_agent(self, agent_id: str) -> type[BaseAgent] | None:
        if not self._enabled.get(agent_id, False):
            return None
        return self._agents.get(agent_id)

    def get_all(self) -> list[dict[str, Any]]:
        results = []
        for aid, meta in self._metadata.items():
            if self._enabled.get(aid, False):
                info = {"id": aid}
                info.update(meta)
                results.append(info)
        return results

    def get_enabled_ids(self) -> list[str]:
        return [aid for aid, enabled in self._enabled.items() if enabled]

    def is_enabled(self, agent_id: str) -> bool:
        return self._enabled.get(agent_id, False)

    def stats(self) -> dict[str, Any]:
        return {
            "total_registered": len(self._agents),
            "total_enabled": len(self.get_enabled_ids()),
            "agents": {aid: meta.get("enabled", False) for aid, meta in self._metadata.items()},
        }

    # --- sync → manifest 同步 ---

    def _sync_manifest_from_metadata(self, aid: str, instance: BaseAgent) -> None:
        from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability as _AC

        existing = self._manifests.get(aid)
        caps = [_AC.from_string(c) if isinstance(c, str) else c for c in instance.capabilities]
        if existing is None:
            self._manifests[aid] = AgentManifest(
                slug=aid,
                name=instance.name,
                description=instance.description,
                capabilities=caps,
                is_active=self._enabled.get(aid, True),
            )
        else:
            existing.name = instance.name
            existing.description = instance.description
            existing.capabilities = caps
            existing.is_active = self._enabled.get(aid, True)

    # --- async AgentRegistryPort 接口 ---

    async def discover(self, capability: str) -> list[AgentManifest]:
        from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability as _AC

        return [
            m
            for m in self._manifests.values()
            if m.is_active and any((c.value if isinstance(c, _AC) else c) == capability for c in m.capabilities)
        ]

    async def get(self, agent_slug: str) -> AgentManifest | None:
        manifest = self._manifests.get(agent_slug)
        if manifest and not self._enabled.get(agent_slug, True):
            manifest.is_active = False
        return manifest

    async def update_health(self, agent_slug: str, health: dict) -> None:
        manifest = self._manifests.get(agent_slug)
        if manifest and "healthy" in health:
            manifest.is_active = health["healthy"]
            self._enabled[agent_slug] = health["healthy"]

    async def list_marketplace(self, filters: dict) -> list[AgentManifest]:
        from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability as _AC

        result = list(self._manifests.values())
        if filters.get("active_only"):
            result = [m for m in result if m.is_active]
        if filters.get("capability"):
            cap = filters["capability"]
            result = [m for m in result if any((c.value if isinstance(c, _AC) else c) == cap for c in m.capabilities)]
        return result

    async def update_metrics(self, agent_slug: str, succeeded: bool, latency_ms: float, token_cost: float) -> None:
        manifest = self._manifests.get(agent_slug)
        if manifest:
            manifest.metrics.update_from_run(succeeded, latency_ms, token_cost)


agent_registry = AgentRegistry()


def register_builtin_agents() -> None:
    from agentportcore.engine.agents.chatbot.graph import ChatbotAgent
    from agentportcore.engine.agents.subagent.graph import SubAgent

    if not agent_registry._agents:
        agent_registry.register(ChatbotAgent, agent_id="ChatbotAgent")
        agent_registry.register(SubAgent, agent_id="SubAgent")
        logger.info("AgentRegistry: builtin agents registered (ChatbotAgent, SubAgent)")
