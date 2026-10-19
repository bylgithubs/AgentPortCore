from __future__ import annotations

from agentmesh.engine.domain.entities.dag import DagNode, DagPlan
from agentmesh.engine.domain.entities.dag_session import DagSession
from loguru import logger


class Replanner:
    def __init__(self, max_replans: int = 3):
        self._max_replans = max_replans
        self._attempts: dict[str, int] = {}

    async def replan_on_failure(self, dag_session: DagSession, failed_node_id: str, reason: str) -> DagPlan | None:
        attempt = self._attempts.get(dag_session.dag_thread_id, 0)
        if attempt >= self._max_replans:
            logger.warning(
                f"Replanner: max replans ({self._max_replans}) reached for session={dag_session.dag_thread_id}"
            )
            return None

        self._attempts[dag_session.dag_thread_id] = attempt + 1
        logger.info(
            f"Replanner: attempt={attempt + 1} session={dag_session.dag_thread_id} "
            f"failed_node={failed_node_id} reason={reason}"
        )

        new_plan = self._build_alternative_plan(dag_session.dag_plan, failed_node_id)
        if new_plan is None:
            return None

        dag_session.dag_plan = new_plan
        dag_session.status = "dag_running"
        return new_plan

    def _build_alternative_plan(self, original: DagPlan, failed_node_id: str) -> DagPlan | None:
        alt_nodes: list[DagNode] = []
        for node in original.nodes:
            if node.node_id == failed_node_id:
                alt_nodes.append(
                    DagNode(
                        node_id=f"{node.node_id}_retry_{self._attempts.get(node.node_id, 0) + 1}",
                        agent_slug=node.agent_slug,
                        description=f"重试: {node.description[:100]}",
                        depends_on=[d for d in node.depends_on if d != failed_node_id],
                    )
                )
            else:
                alt_nodes.append(node)

        waves = self._compute_waves(alt_nodes)
        return DagPlan(
            nodes=alt_nodes,
            waves=waves,
            verify_node=original.verify_node,
            plan_type=original.plan_type,
            complexity_level=original.complexity_level,
            estimated_total_waves=len(waves),
        )

    @staticmethod
    def _compute_waves(nodes: list[DagNode]) -> list[list[str]]:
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
            wave = sorted([n_id for n_id, deg in remaining.items() if deg == 0])
            if not wave:
                break
            waves.append(wave)
            for n_id in wave:
                del remaining[n_id]
                for neighbor in adjacency.get(n_id, []):
                    if neighbor in remaining:
                        remaining[neighbor] -= 1
        return waves
