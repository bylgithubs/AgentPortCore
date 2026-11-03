from __future__ import annotations

import inspect
import time
from typing import Any

from agentportcore.engine.agents.base import MAX_SUBAGENT_DEPTH_DEFAULT, BaseAgent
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

    def _auto_discover_context_slug(self, agent_cls: type[BaseAgent], instance: BaseAgent) -> str | None:
        slug = getattr(instance, "context_schema_slug", None)
        if slug:
            return slug
        try:
            from agentportcore.engine.domain.entities.context import BaseContext as _BC
            for klass in agent_cls.__mro__:
                for attr_name in dir(klass):
                    if attr_name.startswith("_"):
                        continue
                    try:
                        attr = getattr(klass, attr_name, None)
                    except Exception:
                        continue
                    if isinstance(attr, type) and issubclass(attr, _BC) and attr is not _BC:
                        return attr.__name__
        except Exception:
            pass
        return None

    def _register_class(self, agent_cls: type[BaseAgent], *, agent_id: str | None = None, enabled: bool = True) -> str:
        aid = agent_id or agent_cls.__name__
        self._agents[aid] = agent_cls
        self._enabled[aid] = enabled
        instance = agent_cls()
        ctx_slug = self._auto_discover_context_slug(agent_cls, instance)
        self._metadata[aid] = {
            "name": instance.name,
            "description": instance.description,
            "capabilities": list(instance.capabilities),
            "context_schema_slug": ctx_slug,
            "default_config": getattr(instance, "default_config", {}),
            "max_subagent_depth": getattr(instance, "max_subagent_depth", MAX_SUBAGENT_DEPTH_DEFAULT),
            "is_subagent_capable": getattr(instance, "is_subagent_capable", True),
            "supported_plan_levels": list(getattr(instance, "supported_plan_levels", ("direct",))),
            "can_orchestrate": getattr(instance, "can_orchestrate", False),
            "exposes_as_tool": getattr(instance, "exposes_as_tool", False),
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

    async def start_heartbeat_loop(self, interval_seconds: int = 30) -> None:
        """Phase 4: 启动自动心跳循环 — 每隔 interval_seconds 向 CapabilityGraph 上报所有已注册 Agent。"""
        import asyncio
        try:
            from agentportcore.engine.domain.dynamic.services.capability_graph import get_capability_graph
        except Exception:
            logger.warning("AgentRegistry: CapabilityGraph not available, heartbeat loop skipped")
            return
        cg = get_capability_graph()
        if cg is None:
            logger.info("AgentRegistry: CapabilityGraph disabled, heartbeat loop not started")
            return
        logger.info(f"AgentRegistry: starting auto-heartbeat loop (interval={interval_seconds}s)")
        while True:
            try:
                for aid, meta in self._metadata.items():
                    if not self._enabled.get(aid, False):
                        continue
                    caps = meta.get("capabilities", [])
                    inst_id = f"{aid}-{__import__('uuid').uuid4().hex[:6]}"
                    cg.register_heartbeat(
                        slug=aid,
                        instance_id=inst_id,
                        capabilities=caps,
                        runtime_load=0.0,
                    )
            except Exception as exc:
                logger.debug(f"AgentRegistry: heartbeat loop error: {exc}")
            await asyncio.sleep(max(5, interval_seconds))

    # --- sync → manifest 同步 ---

    def _sync_manifest_from_metadata(self, aid: str, instance: BaseAgent) -> None:
        from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability as _AC

        existing = self._manifests.get(aid)
        caps = [_AC.from_string(c) if isinstance(c, str) else c for c in instance.capabilities]
        context_slug = getattr(instance, "context_schema_slug", None)
        default_cfg = dict(getattr(instance, "default_config", {}) or {})
        max_depth = getattr(instance, "max_subagent_depth", MAX_SUBAGENT_DEPTH_DEFAULT)
        sub_capable = getattr(instance, "is_subagent_capable", max_depth > 0)
        plan_levels = tuple(getattr(instance, "supported_plan_levels", ("direct",)))
        orchestrate = getattr(instance, "can_orchestrate", False)
        as_tool = getattr(instance, "exposes_as_tool", False)

        if existing is None:
            self._manifests[aid] = AgentManifest(
                slug=aid,
                name=instance.name,
                description=instance.description,
                capabilities=caps,
                context_schema_slug=context_slug,
                default_config=default_cfg,
                max_subagent_depth=max_depth,
                is_subagent_capable=sub_capable,
                supported_plan_levels=plan_levels,
                can_orchestrate=orchestrate,
                exposes_as_tool=as_tool,
                is_active=self._enabled.get(aid, True),
            )
        else:
            existing.name = instance.name
            existing.description = instance.description
            existing.capabilities = caps
            existing.context_schema_slug = context_slug
            existing.default_config = default_cfg
            existing.max_subagent_depth = max_depth
            existing.is_subagent_capable = sub_capable
            existing.supported_plan_levels = plan_levels
            existing.can_orchestrate = orchestrate
            existing.exposes_as_tool = as_tool
            existing.is_active = self._enabled.get(aid, True)

    # --- async AgentRegistryPort 接口 ---

    async def discover(self, capability: str) -> list[AgentManifest]:
        from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability as _AC

        return [
            m
            for m in self._manifests.values()
            if m.is_active and any((c.value if isinstance(c, _AC) else c) == capability for c in m.capabilities)
        ]

    def list_subagent_capable(self) -> list[AgentManifest]:
        """返回所有允许作为子智能体被引用的骨架 (is_subagent_capable=True && is_active).

        SubAgent 自身 max_subagent_depth=0 但可以作为其他主 Agent 的引用目标 —
        只要 is_subagent_capable 为 True 即可. ChatbotAgent 默认 True, SubAgent 默认 False.
        """
        return [
            m
            for m in self._manifests.values()
            if m.is_active and m.is_subagent_capable
        ]

    def validate_manifest(self, manifest: AgentManifest) -> list[str]:
        """对外部传入的 AgentManifest 做完整校验.

        先跑 manifest.validate() 基础字段, 再跑 validate_with_registry() 引用真实存在性.
        返回空列表 = 全部通过.
        """
        try:
            return manifest.validate_with_registry(self)
        except Exception:
            return manifest.validate()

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
    from agentportcore.engine.agents.critic.graph import CriticAgent
    from agentportcore.engine.agents.legal.graph import LegalReviewerAgent
    from agentportcore.engine.agents.researcher.graph import DeepResearcherAgent
    from agentportcore.engine.agents.risk.graph import RiskAssessorAgent
    from agentportcore.engine.agents.subagent.graph import SubAgent

    if not agent_registry._agents:
        agent_registry.register(ChatbotAgent, agent_id="ChatbotAgent")
        agent_registry.register(SubAgent, agent_id="SubAgent")
        agent_registry.register(DeepResearcherAgent, agent_id="DeepResearcherAgent")
        agent_registry.register(LegalReviewerAgent, agent_id="LegalReviewerAgent")
        agent_registry.register(RiskAssessorAgent, agent_id="RiskAssessorAgent")
        agent_registry.register(CriticAgent, agent_id="CriticAgent")

        try:
            from agentportcore.engine.agents.swarm_v20.graph import SwarmV20Agent
            agent_registry.register(SwarmV20Agent, agent_id="SwarmV20Agent")
            logger.info("AgentRegistry: SwarmV20Agent registered")
        except Exception as exc:
            logger.warning(f"AgentRegistry: SwarmV20Agent registration skipped: {exc}")

        logger.info(
            "AgentRegistry: builtin agents registered "
            "(ChatbotAgent, SubAgent, DeepResearcherAgent, "
            "LegalReviewerAgent, RiskAssessorAgent, CriticAgent)"
        )

    for aid, m in agent_registry._manifests.items():
        errors = agent_registry.validate_manifest(m)
        if errors:
            logger.warning(f"AgentRegistry: manifest[{aid}] validation warnings: {errors}")
        else:
            logger.debug(f"AgentRegistry: manifest[{aid}] validated OK")