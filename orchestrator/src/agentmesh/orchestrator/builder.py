from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any


class ComplexityLevel(enum.StrEnum):
    L1_SIMPLE = "L1"
    L2_MODERATE = "L2"
    L3_COMPLEX = "L3"
    L4_ADVANCED = "L4"

    @property
    def node_count_range(self) -> tuple[int, int]:
        ranges = {
            ComplexityLevel.L1_SIMPLE: (1, 1),
            ComplexityLevel.L2_MODERATE: (2, 3),
            ComplexityLevel.L3_COMPLEX: (3, 5),
            ComplexityLevel.L4_ADVANCED: (5, 8),
        }
        return ranges[self]

    @property
    def max_parallel(self) -> int:
        parallel = {
            ComplexityLevel.L1_SIMPLE: 1,
            ComplexityLevel.L2_MODERATE: 2,
            ComplexityLevel.L3_COMPLEX: 3,
            ComplexityLevel.L4_ADVANCED: 4,
        }
        return parallel[self]

    @property
    def need_verification(self) -> bool:
        return self in (ComplexityLevel.L3_COMPLEX, ComplexityLevel.L4_ADVANCED)


from agentmesh.orchestrator.entities import DagNode, DagPlan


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
    def build(self, input_data: BuildPlanInput) -> DagPlan:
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

            for i in range(subtask_count):
                agent_slug = sub_agents[i - 1] if i > 0 and i - 1 < len(sub_agents) else input_data.primary_agent
                depends_on = (
                    [f"node_{i - 1}"]
                    if input_data.plan_type == "sequential" or (input_data.complexity_level.value == "L1_SIMPLE")
                    else ([] if i == 0 else [f"node_{0}"])
                )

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
