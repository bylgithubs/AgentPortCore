from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.null_logger import NullLogger
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task

if TYPE_CHECKING:
    from collections.abc import Callable

    from agentportcore.engine.domain.ports.agent_registry import AgentRegistryPort
    from agentportcore.engine.domain.ports.agent_stats_repository import AgentStatsRepositoryPort
    from agentportcore.engine.domain.ports.logger import LoggerPort


@dataclass
class AgentMarketCandidate:
    agent_id: str
    score: float
    success_rate: float
    latency_ms: int


@dataclass
class AgentMarket:
    """Agent 市场：基于能力声明 + 历史成功率 + 延迟的动态 Agent 选择。

    通过 provider 回调注入 AgentRegistryPort 和 AgentStatsRepositoryPort，
    避免 domain 层跨层导入。统计数据支持 PostgreSQL 持久化 + 启动时恢复。

    配置通过构造参数注入：flush_interval_seconds / agent_market_enabled。
    """

    _logger: LoggerPort = field(default_factory=NullLogger)
    _agent_stats: dict[str, dict[str, Any]] = field(default_factory=dict)
    _registry_provider: Callable[[], AgentRegistryPort | None] | None = None
    _stats_repo_provider: Callable[[], AgentStatsRepositoryPort | None] | None = None
    _flush_task: asyncio.Task | None = None
    _flush_interval_seconds: int = 60
    _agent_market_enabled: bool = False

    def set_registry_provider(self, provider: Callable[[], AgentRegistryPort | None]) -> None:
        self._registry_provider = provider

    def set_stats_repo_provider(self, provider: Callable[[], AgentStatsRepositoryPort | None]) -> None:
        self._stats_repo_provider = provider

    def set_logger(self, logger: LoggerPort) -> None:
        self._logger = logger

    async def initialize(self) -> None:
        """启动时从 DB 加载历史统计 + 启动后台 flush 循环"""
        if self._stats_repo_provider is None:
            return
        repo = self._stats_repo_provider()
        if repo is None:
            return
        try:
            persisted = await repo.load_all()
            for agent_id, s in persisted.items():
                self._agent_stats[agent_id] = {
                    "total_calls": s.get("total_calls", 0),
                    "successes": s.get("successes", 0),
                    "total_latency_ms": s.get("total_latency_ms", 0),
                    "total_tokens": s.get("total_tokens", 0),
                }
            self._logger.info(f"AgentMarket initialized with {len(persisted)} agents from DB")
        except Exception as exc:
            self._logger.warning(f"AgentMarket load from DB failed: {exc}, starting fresh")

        self._flush_task = safe_create_task(self._flush_loop())

    async def shutdown(self) -> None:
        if self._flush_task is not None:
            self._flush_task.cancel()
            self._flush_task = None
        await self._flush_now()

    async def _flush_loop(self) -> None:
        interval = self._flush_interval_seconds
        try:
            while True:
                await asyncio.sleep(interval)
                await self._flush_now()
        except asyncio.CancelledError:
            pass

    async def _flush_now(self) -> None:
        if self._stats_repo_provider is None:
            return
        repo = self._stats_repo_provider()
        if repo is None:
            return
        snapshot = dict(self._agent_stats)
        for agent_id, s in snapshot.items():
            try:
                calls = s.get("total_calls", 0)
                if calls == 0:
                    continue
                avg_latency = int(s.get("total_latency_ms", 0) / max(calls, 1))
                await repo.upsert(
                    agent_id,
                    success=s.get("successes", 0) >= calls,
                    latency_ms=avg_latency,
                    tokens=s.get("total_tokens", 0),
                )
            except Exception as exc:
                self._logger.warning(f"flush agent stats for {agent_id} failed: {exc}")

    def update_stats(self, agent_id: str, *, success: bool, latency_ms: int, tokens: int = 0) -> None:
        stats = self._agent_stats.setdefault(
            agent_id,
            {
                "total_calls": 0,
                "successes": 0,
                "total_latency_ms": 0,
                "total_tokens": 0,
            },
        )
        stats["total_calls"] += 1
        if success:
            stats["successes"] += 1
        stats["total_latency_ms"] += latency_ms
        stats["total_tokens"] += tokens

    def get_stats(self, agent_id: str) -> dict[str, Any]:
        return dict(self._agent_stats.get(agent_id, {}))

    def get_all_stats(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self._agent_stats.items()}

    async def get_candidates(self, required_capabilities: list[str], top_k: int = 3) -> list[AgentMarketCandidate]:
        candidates = []
        agent_infos = await self._discover_agents(required_capabilities)
        for agent_info in agent_infos:
            agent_caps = [c.lower() for c in agent_info.get("capabilities", [])]
            required_lower = [c.lower() for c in required_capabilities]

            cap_match = sum(1 for rc in required_lower if rc in agent_caps or any(rc in ac for ac in agent_caps))
            if not required_capabilities or cap_match > 0:
                score = 0.5
                stats = self._agent_stats.get(agent_info.get("id", ""), {})
                total = stats.get("total_calls", 0)
                if total >= 10:
                    success_rate = stats["successes"] / total
                    avg_latency = stats["total_latency_ms"] / total
                    score = success_rate * 0.7 + (1.0 - min(avg_latency / 5000, 1.0)) * 0.3
                    latency = int(avg_latency)
                else:
                    success_rate = 1.0
                    latency = 500
                candidates.append(
                    AgentMarketCandidate(
                        agent_id=agent_info.get("id", ""),
                        score=score,
                        success_rate=success_rate,
                        latency_ms=latency,
                    )
                )

        candidates.sort(key=lambda c: c.score, reverse=True)
        return candidates[:top_k]

    async def plan_dynamic_dag(self, query: str, required_capabilities: list[str]) -> list[str]:
        if not self._agent_market_enabled:
            return ["ChatbotAgent"]

        candidates = await self.get_candidates(required_capabilities, top_k=4)
        return [c.agent_id for c in candidates]

    async def _discover_agents(self, required_capabilities: list[str]) -> list[dict[str, Any]]:
        if self._registry_provider is not None:
            registry = self._registry_provider()
            if registry is not None:
                manifests: list[Any] = []
                if required_capabilities:
                    for cap in required_capabilities:
                        manifests.extend(await registry.discover(cap))
                else:
                    manifests = await registry.list_marketplace({})
                seen: set[str] = set()
                result: list[dict[str, Any]] = []
                for m in manifests:
                    mid = getattr(m, "slug", None) or getattr(m, "agent_id", None) or str(m)
                    if mid in seen:
                        continue
                    seen.add(mid)
                    result.append(
                        {
                            "id": mid,
                            "capabilities": list(getattr(m, "capabilities", [])),
                        }
                    )
                if result:
                    return result

        return []


agent_market = AgentMarket()
