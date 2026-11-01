from __future__ import annotations

import warnings as _warnings

from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel

_DEPREC_MSG = (
    "dag_plan_builder.py (v1) is DEPRECATED — use dag_plan_builder_v2.py instead. "
    "Phase 19 PlanCompiler wraps the v2 builder for production-grade plan validation."
)


@dataclass
class BuildPlanInput:
    query: str
    primary_agent: str
    plan_type: str = "dag"
    complexity_level: ComplexityLevel = ComplexityLevel.L2_MODERATE
    sub_agents: list[str] = field(default_factory=list)
    need_verify: bool = False
    custom_nodes: list[dict[str, Any]] = field(default_factory=list)


class DagPlanBuilder:
    """DAG 计划构建器（纯 Python，零外部依赖）

    核心算法：Kahn 拓扑排序 + Wave 并行分组
    复杂度驱动拓扑：L1 串行 → L2 星型 → L3 树型 → L4 多层交叉
    """

    def build(self, input_data: Any) -> DagPlan:
        _warnings.warn(_DEPREC_MSG, DeprecationWarning, stacklevel=2)
        if isinstance(input_data, str):
            input_data = BuildPlanInput(query=input_data, primary_agent="default")
        elif isinstance(input_data, dict):
            input_data = BuildPlanInput(
                query=input_data.get("query") or input_data.get("user_query") or str(input_data),
                primary_agent=input_data.get("primary_agent") or input_data.get("agent") or "default",
                plan_type=input_data.get("plan_type", "dag"),
                complexity_level=input_data.get("complexity_level") or ComplexityLevel.L2_MODERATE,
                sub_agents=input_data.get("sub_agents", []),
                need_verify=input_data.get("need_verify", False),
                custom_nodes=input_data.get("custom_nodes", []),
            )

        nodes: list[DagNode] = []

        if input_data.custom_nodes:
            for custom in input_data.custom_nodes:
                node = DagNode(
                    node_id=custom.get("node_id", f"node_{len(nodes)}"),
                    agent_slug=custom.get("agent_slug", input_data.primary_agent),
                    description=custom.get("description", input_data.query[:200]),
                    depends_on=custom.get("depends_on", []),
                )
                nodes.append(node)
        else:
            sub_agents = input_data.sub_agents or []
            if not sub_agents and input_data.complexity_level.value != "L1":
                sub_agents = self._default_sub_agents(input_data.complexity_level)

            subtask_count = input_data.complexity_level.node_count_range[0] + min(
                len(sub_agents),
                input_data.complexity_level.node_count_range[1] - input_data.complexity_level.node_count_range[0],
            )
            subtask_count = min(subtask_count, len(sub_agents) + 1)

            depends_on_map = self._generate_depends_on(subtask_count, input_data)

            for i in range(subtask_count):
                agent_slug = sub_agents[i - 1] if i > 0 and i - 1 < len(sub_agents) else input_data.primary_agent
                depends_on = depends_on_map.get(i, [])

                node = DagNode(
                    node_id=f"node_{i}",
                    agent_slug=agent_slug,
                    description=f"子任务 {i + 1}: {input_data.query[:100]}",
                    depends_on=depends_on,
                )
                nodes.append(node)

        if input_data.need_verify or input_data.complexity_level.need_verification:
            verify_node = DagNode(
                node_id="verify",
                agent_slug="verify",
                description="综合验证所有子任务输出的正确性和一致性",
                depends_on=[n.node_id for n in nodes if n.node_id != "verify"],
                status="pending",
            )
            nodes.append(verify_node)

        waves = self._compute_waves(nodes)

        return DagPlan(
            nodes=nodes,
            waves=waves,
            verify_node=next((n for n in nodes if n.node_id == "verify"), None),
            plan_type=input_data.plan_type,
            complexity_level=input_data.complexity_level.value,
            estimated_total_waves=len(waves),
        )

    def _generate_depends_on(self, subtask_count: int, input_data: BuildPlanInput) -> dict[int, list[str]]:
        """按复杂度等级生成拓扑依赖 — 决定 wave 深度。"""
        if subtask_count <= 1:
            return {0: []}

        level = input_data.complexity_level.value
        depends_on: dict[int, list[str]] = {}

        if input_data.plan_type == "sequential" or level == "L1_SIMPLE":
            for i in range(subtask_count):
                depends_on[i] = [f"node_{i - 1}"] if i > 0 else []

        elif level == "L2_MODERATE":
            for i in range(subtask_count):
                depends_on[i] = ["node_0"] if i > 0 else []

        elif level == "L3_COMPLEX":
            mid = max(2, subtask_count // 2)
            for i in range(subtask_count):
                if i == 0:
                    depends_on[i] = []
                elif i <= mid:
                    depends_on[i] = ["node_0"]
                else:
                    depends_on[i] = [f"node_{1 + (i - mid) % (mid - 1)}"]

        elif level == "L4_ADVANCED":
            for i in range(subtask_count):
                if i == 0:
                    depends_on[i] = []
                elif i <= 2:
                    depends_on[i] = ["node_0"]
                elif i <= 5:
                    depends_on[i] = [f"node_{1 + (i - 3) % 2}"]
                else:
                    depends_on[i] = [f"node_{i - 3}", f"node_{i - 2}"]

        else:
            for i in range(subtask_count):
                depends_on[i] = []

        return depends_on

    def _default_sub_agents(self, level: ComplexityLevel) -> list[str]:
        defaults: dict[str, list[str]] = {
            "L2": ["researcher_agent"],
            "L3": ["researcher_agent", "analyst_agent", "writer_agent"],
            "L4": ["researcher_agent", "analyst_agent", "coder_agent", "writer_agent", "reviewer_agent"],
        }
        return defaults.get(level.value, defaults["L2"])

    def _compute_waves(self, nodes: list[DagNode]) -> list[list[str]]:
        node_map = {n.node_id: n for n in nodes}
        in_degree: dict[str, int] = dict.fromkeys(node_map, 0)
        adjacency: dict[str, list[str]] = {n_id: [] for n_id in node_map}

        for node in nodes:
            for dep_id in node.depends_on:
                if dep_id in node_map:
                    adjacency[dep_id].append(node.node_id)
                    in_degree[node.node_id] += 1

        waves: list[list[str]] = []
        remaining = dict(in_degree)

        while remaining:
            wave = [n_id for n_id, deg in remaining.items() if deg == 0]
            if not wave:
                break
            waves.append(sorted(wave))
            for n_id in wave:
                del remaining[n_id]
                for neighbor in adjacency.get(n_id, []):
                    if neighbor in remaining:
                        remaining[neighbor] -= 1

        return waves