from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentRecord:
    agent_id: str
    version: str = "1.0.0"
    slug: str = ""
    name: str = ""
    description: str = ""
    capabilities: list[str] = field(default_factory=list)
    endpoint: str | None = None
    owner: str = ""
    is_remote: bool = False
    registered_at: float = field(default_factory=time.time)
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    avg_latency_ms: float = 500.0
    success_rate: float = 1.0
    total_calls: int = 0


class AgentMarketRepository:
    """Agent Market 动态注册中心 —— 内存实现，接口与 PostgreSQL 版本一致。

    生产部署时替换为 SQLAlchemy/PostgreSQL 实现（agents 表 + agent_stats 表），
    当前接口契约已完整覆盖 CRUD + 能力匹配 + 统计更新。
    """

    def __init__(self) -> None:
        self._agents: dict[str, AgentRecord] = {}
        self._stats: dict[str, dict[str, float | int]] = {}

    def register(self, record: AgentRecord) -> AgentRecord:
        self._agents[record.agent_id] = record
        self._stats.setdefault(record.agent_id, {"total_calls": 0, "successes": 0, "total_latency_ms": 0.0})
        return record

    def unregister(self, agent_id: str) -> bool:
        removed = self._agents.pop(agent_id, None) is not None
        self._stats.pop(agent_id, None)
        return removed

    def get(self, agent_id: str) -> AgentRecord | None:
        return self._agents.get(agent_id)

    def list_all(self) -> list[AgentRecord]:
        return sorted(self._agents.values(), key=lambda a: (a.slug, a.version))

    def update_stats(self, agent_id: str, *, success: bool, latency_ms: float, tokens: int = 0) -> None:
        stats = self._stats.setdefault(agent_id, {"total_calls": 0, "successes": 0, "total_latency_ms": 0.0})
        stats["total_calls"] = int(stats["total_calls"]) + 1
        if success:
            stats["successes"] = int(stats["successes"]) + 1
        stats["total_latency_ms"] = float(stats["total_latency_ms"]) + latency_ms

        agent = self._agents.get(agent_id)
        if agent is not None:
            total = int(stats["total_calls"])
            successes = int(stats["successes"])
            agent.success_rate = successes / total if total > 0 else 1.0
            agent.avg_latency_ms = float(stats["total_latency_ms"]) / total if total > 0 else 500.0
            agent.total_calls = total

    def find_by_capabilities(self, required: list[str], top_k: int = 3) -> list[AgentRecord]:
        required_lower = [c.lower() for c in required]
        scored: list[tuple[float, AgentRecord]] = []
        for agent in self._agents.values():
            caps_lower = [c.lower() for c in agent.capabilities]
            if not required_lower:
                cap_score = 1.0
            else:
                matches = sum(1 for rc in required_lower if rc in caps_lower or any(rc in c for c in caps_lower))
                cap_score = matches / len(required_lower) if required_lower else 1.0
            if cap_score == 0:
                continue
            reliability = agent.success_rate
            performance = 1.0 - min(agent.avg_latency_ms / 5000.0, 1.0)
            final = cap_score * 0.4 + reliability * 0.4 + performance * 0.2
            scored.append((final, agent))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [a for _, a in scored[:top_k]]

    def stats_summary(self) -> dict[str, Any]:
        total = len(self._agents)
        remote = sum(1 for a in self._agents.values() if a.is_remote)
        return {"total_agents": total, "remote_agents": remote, "local_agents": total - remote}


agent_market_repository = AgentMarketRepository()
