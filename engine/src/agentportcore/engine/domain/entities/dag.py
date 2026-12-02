from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from agentportcore.engine.domain.entities.execution_mode import (
    ExecutionMode,
    ExecutionModeConfig,
    get_default_config,
)


@dataclass
class DagNodePatch:
    """Phase 12: Replanner 对单个 DagNode 的增量修改."""
    node_id: str
    agent_slug: str | None = None
    description: str | None = None
    status: str | None = None
    execution_mode: ExecutionMode | None = None
    depends_on_add: list[str] = field(default_factory=list)
    depends_on_remove: list[str] = field(default_factory=list)
    priority_override: int | None = None
    error: str | None = None
    patch_reason: str = ""


@dataclass
class DagPlanPatch:
    """Phase 12: Replanner 原子性修改 DAG 的增量 Patch.

    Replanner 不再直接 mutate DagPlan, 而是生成 Patch, 由 Supervisor 统一应用.
    解决并发安全 + 可审计 (每 Patch 有 reason + applied_at 时间戳).

    Phase 30: 追加 patch_id / expected_version, 支撑 DagPlanPatchApplicatorV2 的版本号校验 + 审计日志.
    """
    patch_id: str = field(default_factory=lambda: f"patch_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S_%f')}")
    expected_version: int | None = None
    added_nodes: list[Any] = field(default_factory=list)
    removed_node_ids: list[str] = field(default_factory=list)
    modified_nodes: dict[str, DagNodePatch] = field(default_factory=dict)
    added_edges: list[tuple[str, str]] = field(default_factory=list)
    removed_edges: list[tuple[str, str]] = field(default_factory=list)
    patch_reason: str = ""
    patch_applied_at: float | None = None
    applied: bool = False
    replan_strategy: Literal["S1_retry", "S2_fallback", "S3_skip", "S4_llm", "S5_expand", "S6_reshuffle"] | None = None

    @property
    def has_changes(self) -> bool:
        """判断是否实际携带修改."""
        return bool(
            self.added_nodes
            or self.removed_node_ids
            or self.added_edges
            or self.removed_edges
            or self.modified_nodes
        )

    def apply_to(self, dag_plan: Any) -> Any:
        """原子性应用 patch (加锁后串行执行).

        返回一个 **新** DagPlan, 不 mutate 原对象 (浅拷贝 + 深度应用修改).
        """
        if self.applied:
            return dag_plan

        new_plan = copy.deepcopy(dag_plan)
        node_map = {n.node_id: n for n in new_plan.nodes}

        for nid in self.removed_node_ids:
            new_plan.nodes = [n for n in new_plan.nodes if n.node_id != nid]

        for new_node in self.added_nodes:
            if getattr(new_node, "node_id", "") not in node_map:
                new_plan.nodes.append(new_node)
                node_map[new_node.node_id] = new_node

        for node_id, patch in self.modified_nodes.items():
            if node_id not in node_map:
                continue
            node = node_map[node_id]
            if patch.agent_slug is not None:
                node.agent_slug = patch.agent_slug
            if patch.description is not None:
                node.description = patch.description
            if patch.status is not None:
                node.status = patch.status
            if patch.execution_mode is not None:
                node.execution_mode = patch.execution_mode
            if patch.error is not None:
                node.error = patch.error
            if patch.priority_override is not None:
                node.priority = patch.priority_override
            for dep in patch.depends_on_add:
                if dep not in node.depends_on:
                    node.depends_on.append(dep)
            node.depends_on = [d for d in node.depends_on if d not in patch.depends_on_remove]

        # 重建 waves (简单拓扑序)
        from collections import defaultdict, deque
        all_deps: dict[str, set[str]] = defaultdict(set)
        for n in new_plan.nodes:
            for d in getattr(n, "depends_on", []) or []:
                all_deps[n.node_id].add(d)
        indeg = {n.node_id: len(all_deps[n.node_id]) for n in new_plan.nodes}
        adj = defaultdict(list)
        for nid, deps in all_deps.items():
            for d in deps:
                adj[d].append(nid)
        queue: deque[str] = deque([nid for nid, d in indeg.items() if d == 0])
        waves: list[list[str]] = []
        while queue:
            size = len(queue)
            wave: list[str] = []
            for _ in range(size):
                nid = queue.popleft()
                wave.append(nid)
                for nxt in adj[nid]:
                    indeg[nxt] -= 1
                    if indeg[nxt] == 0:
                        queue.append(nxt)
            waves.append(wave)
        new_plan.waves = waves
        new_plan.estimated_total_waves = len(waves)

        # Phase 30: 版本号自动递增 —— 支撑 DagPlanPatchApplicatorV2 版本校验闭环
        new_plan.version = getattr(new_plan, "version", 1) + 1

        self.applied = True
        import time as _t
        self.patch_applied_at = _t.time()
        return new_plan

    def merge_with(self, other: DagPlanPatch, *, strategy: Literal["fail", "latest_wins", "merge"] = "latest_wins") -> DagPlanPatch:
        """合并两个 Patch, 冲突处理按 strategy."""
        merged = DagPlanPatch(patch_reason=f"{self.patch_reason} | {other.patch_reason}")
        merged.added_nodes = list(self.added_nodes) + list(other.added_nodes)
        merged.removed_node_ids = list(set(self.removed_node_ids) | set(other.removed_node_ids))
        merged.added_edges = list(set(self.added_edges) | set(other.added_edges))
        merged.removed_edges = list(set(self.removed_edges) | set(other.removed_edges))

        for nid, p in self.modified_nodes.items():
            merged.modified_nodes[nid] = p
        conflicts: list[str] = []
        for nid, p in other.modified_nodes.items():
            if nid in merged.modified_nodes:
                conflicts.append(nid)
                if strategy == "fail":
                    continue
                if strategy == "latest_wins":
                    merged.modified_nodes[nid] = p
                elif strategy == "merge":
                    existing = merged.modified_nodes[nid]
                    if p.agent_slug is not None:
                        existing.agent_slug = p.agent_slug
                    if p.status is not None:
                        existing.status = p.status
                    if p.execution_mode is not None:
                        existing.execution_mode = p.execution_mode
            else:
                merged.modified_nodes[nid] = p

        return merged


@dataclass
class DagNode:
    node_id: str
    agent_slug: str
    description: str = ""

    scope: Literal["outer", "kernel"] = "kernel"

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

    # ── P2: Causal Graph 演进 (预留字段, 默认空, 向后兼容) ─────
    causes: list[str] = field(default_factory=list)
    """显式因果依赖: node A.causes=[B, C] 表示 A 必须因果先于 B/C 完成 (区别于 depends_on 的拓扑序).

    当为空时执行器沿用 depends_on 拓扑序; 当非空时执行器可做因果序求值 (Phase 8+ 执行器升级).
    """

    @property
    def has_explicit_causes(self) -> bool:
        return bool(self.causes)

    @property
    def resolved_mode_config(self) -> ExecutionModeConfig:
        return self.execution_mode_config or get_default_config(self.execution_mode)


@dataclass
class SubflowNode(DagNode):
    """子流程节点 — Plan 内核可调用的 SOP 固定 DAG 模板."""

    subflow_id: str = ""
    input_mapping: dict[str, str] = field(default_factory=dict)
    output_key: str = ""
    nested_depth: int = 0

    @property
    def is_subflow(self) -> bool:
        return bool(self.subflow_id)


MAX_SUBFLOW_NESTING_DEPTH = 3


class SubflowDepthExceededError(Exception):
    """子流程嵌套深度超限."""


class SubflowCycleError(Exception):
    """子流程循环调用."""


def validate_subflow_chain(
    subflow_id: str,
    visited: list[str],
    depth: int,
    max_depth: int = MAX_SUBFLOW_NESTING_DEPTH,
) -> None:
    if depth > max_depth:
        raise SubflowDepthExceededError(
            f"子流程嵌套深度 {depth} 超过上限 {max_depth}"
        )
    if subflow_id in visited:
        cycle = " → ".join([*visited, subflow_id])
        raise SubflowCycleError(f"检测到子流程循环调用: {cycle}")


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

    # ── Phase 30: DagPlan 版本号 —— 支撑 DagPlanPatchApplicatorV2 版本校验 ────
    version: int = 1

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

    # ── P2: Causal Graph 演进 (动态计算, 向后兼容) ───────────
    @property
    def causal_graph(self) -> dict[str, list[str]]:
        """返回显式因果依赖图 {node_id: [causes...]}

        - 当所有 node.causes 为空时返回 {} (纯 DAG 模式)
        - 当存在显式 causes 时返回完整因果图
        - 与 depends_on 的区别: depends_on 是拓扑序, causes 是语义因果序
        """
        return {n.node_id: n.causes for n in self.nodes if n.has_explicit_causes}

    @property
    def has_explicit_causal_links(self) -> bool:
        return bool(self.causal_graph)

    def to_causal_graph(self) -> Any:
        """Phase 16: DagPlan → CausalGraph 双向转换 (与 CausalGraph.to_dag_plan 对称).

        将 DagPlan.nodes + DagNode.depends_on + DagNode.causes 转为 CausalGraph.
        CausalGraph 向下兼容 DagPlan (已有 to_dag_plan 方法), 本方法补齐向上转换.
        """
        try:
            from agentportcore.engine.domain.entities.causal import CausalEdge, CausalGraph
        except Exception:
            return None
        edges: list[CausalEdge] = []
        seen: set[tuple[str, str, str]] = set()
        for node in self.nodes:
            for dep in getattr(node, "depends_on", []) or []:
                key = (node.node_id, dep, "depends_on")
                if key not in seen:
                    edges.append(CausalEdge(edge_type="depends_on", from_node=dep, to_node=node.node_id))
                    seen.add(key)
            for cause in getattr(node, "causes", []) or []:
                key = (node.node_id, cause, "causes")
                if key not in seen:
                    edges.append(CausalEdge(edge_type="causes", from_node=node.node_id, to_node=cause))
                    seen.add(key)
        return CausalGraph(nodes=list(self.nodes), causal_edges=edges, graph_version=2)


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
    replan_checkpoints: list[dict[str, Any]] = field(default_factory=list)
    uid: str | None = None

    def is_complete(self) -> bool:
        return self.status == "dag_completed"

    def is_failed(self) -> bool:
        return self.status == "dag_failed"

    def all_waves_done(self, completed_node_ids: set[str]) -> bool:
        return {n.node_id for n in self.dag_plan.nodes}.issubset(completed_node_ids)
