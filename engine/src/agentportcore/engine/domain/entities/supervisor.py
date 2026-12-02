"""Phase 11: SupervisorLoop 状态实体 + BatchReplanner 请求/响应。

与 DagPlan / DagNode 解耦，独立的 TypedDict/dataclass。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class NodeFailure:
    """Phase 12: Replanner 消费的节点故障事件."""
    node_id: str
    reason: str = ""
    error_message: str = ""
    suggested_strategy: Literal["retry", "fallback", "skip", "expand", "reshuffle"] | None = None
    upstream_failure_node_ids: list[str] = field(default_factory=list)
    occurred_at: float = field(default_factory=time.time)


@dataclass
class BatchReplanRequest:
    """Phase 12: BatchReplanner 输入."""
    dag_plan: Any
    node_failures: list[NodeFailure] = field(default_factory=list)
    supervisor_hint: str = ""
    iteration: int = 0
    max_parallel_groups: int = 4
    conflict_resolution: Literal["fail", "latest_wins", "merge"] = "latest_wins"


@dataclass
class BatchReplanResult:
    """Phase 12: BatchReplanner 输出."""
    total_nodes_processed: int = 0
    patches: list[Any] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    failed_groups: list[str] = field(default_factory=list)
    blackboard_delta: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: float = 0.0
