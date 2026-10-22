from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.dag import DagPlan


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
