from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class DagNode:
    node_id: str
    agent_slug: str
    description: str
    depends_on: list[str] = field(default_factory=list)
    status: str = "pending"
    result: dict[str, Any] | None = None
    error: str | None = None
    latency_ms: float | None = None


@dataclass
class DagPlan:
    nodes: list[DagNode] = field(default_factory=list)
    waves: list[list[str]] = field(default_factory=list)
    verify_node: DagNode | None = None
    plan_type: str = "dag"
    complexity_level: str = "L2"
    estimated_total_waves: int = 0

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def is_empty(self) -> bool:
        return len(self.nodes) == 0
