from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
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


@dataclass
class DagSession:
    dag_thread_id: str
    dag_plan: DagPlan
    node_thread_ids: dict[str, str] = field(default_factory=dict)
    status: str = "dag_running"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC).replace(tzinfo=None))
    completed_at: datetime | None = None
    final_output: str | None = None

    def is_complete(self) -> bool:
        return self.status == "dag_completed"

    def is_failed(self) -> bool:
        return self.status == "dag_failed"

    def all_waves_done(self, completed_node_ids: set[str]) -> bool:
        return {n.node_id for n in self.dag_plan.nodes}.issubset(completed_node_ids)
