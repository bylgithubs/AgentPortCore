from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability


@dataclass
class ToolManifest:
    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    side_effect: str = "read_only"


@dataclass
class AgentMetrics:
    total_runs: int = 0
    success_count: int = 0
    failure_count: int = 0
    avg_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    avg_token_cost: float = 0.0

    @property
    def success_rate(self) -> float:
        if self.total_runs == 0:
            return 0.0
        return self.success_count / self.total_runs

    def update_from_run(self, succeeded: bool, latency_ms: float, token_cost: float) -> None:
        self.total_runs += 1
        if succeeded:
            self.success_count += 1
        else:
            self.failure_count += 1
        self.avg_latency_ms = (self.avg_latency_ms * (self.total_runs - 1) + latency_ms) / self.total_runs
        self.avg_token_cost = (self.avg_token_cost * (self.total_runs - 1) + token_cost) / self.total_runs


@dataclass
class AgentManifest:
    slug: str
    name: str
    version: str = "0.1.0"
    author: str = ""
    description: str = ""
    capabilities: list[AgentCapability] = field(default_factory=list)
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    tools: list[ToolManifest] = field(default_factory=list)
    knowledge_bases: list[str] = field(default_factory=list)
    mcp_servers: list[str] = field(default_factory=list)
    metrics: AgentMetrics = field(default_factory=AgentMetrics)
    tags: list[str] = field(default_factory=list)
    is_active: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC).replace(tzinfo=None))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC).replace(tzinfo=None))
