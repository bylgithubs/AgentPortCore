from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode


@dataclass
class PlannerNode:
    node_id: str
    agent_slug: str
    description: str = ""
    task_description: str | None = None
    depends_on: list[str] = field(default_factory=list)
    execution_mode_hint: str | None = None
    priority: int = 50
    condition_expr: str | None = None
    condition_hint: str | None = None
    output_key: str | None = None

    def to_dag_node(self) -> DagNode:
        mode = ExecutionMode.COLLABORATIVE
        if self.execution_mode_hint:
            try:
                mode = ExecutionMode(self.execution_mode_hint.lower())
            except Exception:
                pass
        return DagNode(
            node_id=self.node_id,
            agent_slug=self.agent_slug,
            description=self.description,
            task_description=self.task_description,
            depends_on=list(self.depends_on),
            execution_mode=mode,
            priority=self.priority,
            condition_expr=self.condition_expr,
            condition_hint=self.condition_hint,
            output_key=self.output_key,
            planner_source="planner_agent",
        )


@dataclass
class PlannerCausalEdge:
    from_node_id: str
    to_node_id: str
    edge_type: str = "depends_on"
    condition_expr: str | None = None
    max_loops: int | None = None


@dataclass
class PlannerOutput:
    nodes: list[PlannerNode] = field(default_factory=list)
    reasoning: str = ""
    primary_agent: str = ""
    plan_type: str = "dag"
    causal_edges: list[PlannerCausalEdge] = field(default_factory=list)

    def to_dag_nodes(self) -> list[DagNode]:
        return [n.to_dag_node() for n in self.nodes]

    @property
    def node_ids(self) -> list[str]:
        return [n.node_id for n in self.nodes]

    def is_valid_topology(self) -> bool:
        node_ids = set(self.node_ids)
        adjacency: dict[str, list[str]] = {nid: [] for nid in node_ids}
        in_degree: dict[str, int] = {nid: 0 for nid in node_ids}
        for n in self.nodes:
            for dep in n.depends_on:
                if dep in node_ids:
                    adjacency[dep].append(n.node_id)
                    in_degree[n.node_id] += 1
        remaining = dict(in_degree)
        wave_count = 0
        while remaining:
            wave = [nid for nid, deg in remaining.items() if deg == 0]
            if not wave:
                return False
            wave_count += 1
            for nid in wave:
                del remaining[nid]
                for neighbor in adjacency.get(nid, []):
                    if neighbor in remaining:
                        remaining[neighbor] -= 1
        return True

    def compute_waves(self) -> list[list[str]]:
        node_ids = set(self.node_ids)
        adjacency: dict[str, list[str]] = {nid: [] for nid in node_ids}
        in_degree: dict[str, int] = {nid: 0 for nid in node_ids}
        for n in self.nodes:
            for dep in n.depends_on:
                if dep in node_ids:
                    adjacency[dep].append(n.node_id)
                    in_degree[n.node_id] += 1
        waves: list[list[str]] = []
        remaining = dict(in_degree)
        while remaining:
            wave = sorted([nid for nid, deg in remaining.items() if deg == 0])
            if not wave:
                break
            waves.append(wave)
            for nid in wave:
                del remaining[nid]
                for neighbor in adjacency.get(nid, []):
                    if neighbor in remaining:
                        remaining[neighbor] -= 1
        return waves

    @classmethod
    def from_dag_plan(cls, dag_plan: DagPlan) -> PlannerOutput:
        nodes: list[PlannerNode] = []
        primary = dag_plan.nodes[0].agent_slug if dag_plan.nodes else ""
        for n in dag_plan.nodes:
            nodes.append(PlannerNode(
                node_id=n.node_id,
                agent_slug=n.agent_slug,
                description=n.description,
                task_description=n.task_description,
                depends_on=list(n.depends_on),
                execution_mode_hint=n.execution_mode.value if n.execution_mode else None,
                priority=n.priority,
                condition_expr=n.condition_expr,
                condition_hint=getattr(n, "condition_hint", None),
                output_key=n.output_key,
            ))
        return cls(
            nodes=nodes,
            primary_agent=primary,
            plan_type=dag_plan.plan_type,
        )


@dataclass
class BuildPlanInput:
    query: str
    primary_agent: str
    plan_type: str = "dag"
    complexity_level: Any = None
    sub_agents: list[str] = field(default_factory=list)
    need_verify: bool = False
    custom_nodes: list[dict[str, Any]] = field(default_factory=list)
