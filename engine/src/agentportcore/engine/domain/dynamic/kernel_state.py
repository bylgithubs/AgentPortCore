"""Phase 1 (Workflow-Led): KernelState — 主 Workflow PLAN 节点与内核 DagPlan 的桥接协议.

PLAN 节点 (outer) 通过 PlanNodeInput 向内核提交规划请求,
内核产出 DagPlan 后由 PlanNodeOutput 返回给 outer 外壳.
外壳仅消费 PlanNodeOutput, 不直接触碰内核内部状态.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from agentportcore.engine.domain.entities.dag import DagPlan


@dataclass
class PlanNodeInput:
    """PLAN 节点输入 — 内核规划的请求体."""

    user_query: str
    complexity_level: str = "L2"
    context: dict[str, Any] = field(default_factory=dict)
    budget_limit: int | None = None
    required_capabilities: list[str] = field(default_factory=list)
    plan_memory_match_enabled: bool = True
    fixed_template_enabled: bool = True
    llm_model: str | None = None
    strict_compile: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_query": self.user_query,
            "complexity_level": self.complexity_level,
            "context": self.context,
            "budget_limit": self.budget_limit,
            "required_capabilities": self.required_capabilities,
            "plan_memory_match_enabled": self.plan_memory_match_enabled,
            "fixed_template_enabled": self.fixed_template_enabled,
            "llm_model": self.llm_model,
            "strict_compile": self.strict_compile,
        }


@dataclass
class PlanNodeOutput:
    """PLAN 节点输出 — 内核规划的产物 (外壳仅消费此物)."""

    plan: DagPlan | None
    source: Literal["plan_memory", "fixed_template", "swarm_v20"] = "fixed_template"
    matched_plan_id: int | None = None
    similarity: float | None = None
    compile_warnings: list[str] = field(default_factory=list)
    compile_errors: list[str] = field(default_factory=list)
    estimated_total_latency_ms: float | None = None

    @property
    def is_compilable(self) -> bool:
        return len(self.compile_errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "matched_plan_id": self.matched_plan_id,
            "similarity": self.similarity,
            "compile_warnings": self.compile_warnings,
            "compile_errors": self.compile_errors,
            "estimated_total_latency_ms": self.estimated_total_latency_ms,
            "node_count": len(self.plan.nodes) if self.plan is not None else 0,
        }


@dataclass
class KernelStateRef:
    """内核状态句柄 — 外壳持有此引用以读取内核产物.

    外壳不直接持有 DagPlan 可变引用, 而是通过此句柄的 snapshot() 获取只读快照.
    """

    run_id: str
    plan: DagPlan
    completed_node_ids: set[str] = field(default_factory=set)
    failed_node_ids: set[str] = field(default_factory=set)
    outputs: dict[str, Any] = field(default_factory=dict)
    final_output: str | None = None
    status: str = "pending"

    def snapshot(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "node_count": len(self.plan.nodes),
            "completed": sorted(self.completed_node_ids),
            "failed": sorted(self.failed_node_ids),
            "outputs": {k: str(v)[:200] for k, v in self.outputs.items()},
            "final_output": self.final_output,
        }