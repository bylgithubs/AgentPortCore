"""Phase 11: SupervisorLoop 状态实体 + BatchReplanner 请求/响应。

与 DagPlan / DagNode 解耦，独立的 TypedDict/dataclass。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict


SupervisorDecision = Literal["CONTINUE", "REPLAN", "ADAPT", "FINISH", "ABORT"]


class PlannerAgentSupervisorState(TypedDict, total=False):
    """Phase 11: PlannerAgent While-Loop 完整状态。

    从 Phase 6 PlannerAgentState 扩展，增加 Supervisor 循环迭代字段。
    LangGraph Pregel 驱动, 每轮迭代推进 current_wave_index.
    """
    query: str
    complexity_level: str
    conversation_history: list[dict[str, str]]
    available_agents: list[str]
    baseline_plan: Any
    plan_result: Any
    adapt_result: Any
    final_plan: Any
    error: str | None

    iteration: int
    max_iterations: int
    current_wave_index: int
    execution_results: list[Any]
    failed_nodes: list[Any]
    replan_count: int
    supervisor_decision: SupervisorDecision | None
    supervisor_rationale: str
    suggested_action: str | None
    blackboard_snapshot: dict[str, Any] | None
    execution_started_at: float
    execution_elapsed_ms: int
    session: Any
    blackboard: Any
    ctx: dict[str, Any]


@dataclass
class WaveStepResult:
    """Phase 11: DagExecutorV2.execute_wave_step 单步执行结果."""
    completed: bool = False
    wave_index: int = 0
    node_results: list[Any] = field(default_factory=list)
    blackboard_delta: dict[str, bool] = field(default_factory=dict)
    meta_cognition_signal: dict[str, Any] | None = None
    failed_node_ids: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0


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