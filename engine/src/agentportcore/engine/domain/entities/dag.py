from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from agentportcore.engine.domain.entities.execution_mode import (
    ExecutionMode,
    ExecutionModeConfig,
    get_default_config,
)


@dataclass
class DagNode:
    node_id: str
    agent_slug: str
    description: str = ""

    task_description: str | None = None

    depends_on: list[str] = field(default_factory=list)

    config_instance_id: str | None = None

    assigned_by: str | None = None

    execution_mode: ExecutionMode = ExecutionMode.COLLABORATIVE
    execution_mode_config: ExecutionModeConfig | None = None

    input_mapping: dict[str, str] = field(default_factory=dict)
    output_key: str | None = None

    verify_by: str | None = None

    inherit_from: list[str] = field(default_factory=list)

    fork_context: bool = False

    condition_expr: str | None = None

    priority: int = 50

    branches: dict[str, str] = field(default_factory=dict)

    status: str = "pending"
    result: Any | None = None
    error: str | None = None
    latency_ms: float | None = None

    thread_id: str | None = None

    # ── Phase 7: LLM Conditional ────────────────────────────────
    condition_hint: str | None = None
    condition_llm_label: str | None = None

    # ── Phase 10: Federation ────────────────────────────────────
    routing_metadata: dict[str, Any] = field(default_factory=dict)

    # ── Phase 6: LLM Native Planner metadata ──────────────────
    planner_source: str | None = None

    @property
    def resolved_mode_config(self) -> ExecutionModeConfig:
        return self.execution_mode_config or get_default_config(self.execution_mode)


@dataclass
class DagPlan:
    nodes: list[DagNode] = field(default_factory=list)
    waves: list[list[str]] = field(default_factory=list)
    verify_node: DagNode | None = None
    plan_type: str = "dag"
    complexity_level: str = "L2"
    estimated_total_waves: int = 0

    group_chat_participants: list[str] = field(default_factory=list)
    group_chat_rounds: int = 0
    group_chat_orchestrator: str = "rule"

    # ── Phase 6: LLM Native Planner 元数据 ──────────────────────
    planner_source: str | None = None
    planner_reasoning: str | None = None
    build_strategy: str | None = None

    # ── Phase 5 Deep: Plan Adaptation 基线追踪 ──────────────────
    baseline_plan_id: str | None = None
    baseline_similarity: float | None = None

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def is_empty(self) -> bool:
        return len(self.nodes) == 0

    @property
    def is_group_chat(self) -> bool:
        return self.group_chat_rounds > 0 and len(self.group_chat_participants) > 0

    @property
    def node_map(self) -> dict[str, DagNode]:
        return {n.node_id: n for n in self.nodes}


@dataclass
class DagSession:
    dag_thread_id: str
    dag_plan: DagPlan
    parent_run_id: str | None = None
    node_thread_ids: dict[str, str] = field(default_factory=dict)
    status: str = "dag_running"
    replan_round: int = 0
    active_nodes: list[str] = field(default_factory=list)
    priority_queue: list[tuple[int, str]] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None
    final_output: str | None = None

    instance_candidates: dict | None = None
    user_query: str = ""
    last_error: str = ""

    def is_complete(self) -> bool:
        return self.status == "dag_completed"

    def is_failed(self) -> bool:
        return self.status == "dag_failed"

    def all_waves_done(self, completed_node_ids: set[str]) -> bool:
        return {n.node_id for n in self.dag_plan.nodes}.issubset(completed_node_ids)