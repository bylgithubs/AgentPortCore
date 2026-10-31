from __future__ import annotations

import logging
import uuid
from typing import Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan


class DynamicNodeManager:
    """Phase 8: 运行时动态节点增删管理器.

    - append_node(): 在末尾追加新节点（自动计算 depends_on = 所有现有节点）
    - insert_before(): 在指定节点前插入
    - insert_after(): 在指定节点后追加（depends_on = target.node_id）
    - remove_node(): 移除节点 + 下游节点重算 depends_on
    - compute_waves(): 拓扑重算（与 Replanner._compute_waves 保持一致）
    - count_dynamic_nodes(): 追踪累计动态新增节点
    """

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(__name__)
        self._dynamic_added_total = 0

    def append_node(
        self,
        plan: DagPlan,
        *,
        agent_slug: str,
        description: str,
        task_description: str | None = None,
        depends_on: list[str] | None = None,
        priority: int = 50,
    ) -> DagNode:
        existing_ids = {n.node_id for n in plan.nodes}
        deps = depends_on or self._all_node_ids(plan)
        deps = [d for d in deps if d in existing_ids]

        new_id = f"dyn_{uuid.uuid4().hex[:8]}"
        node = DagNode(
            node_id=new_id,
            agent_slug=agent_slug,
            description=description,
            task_description=task_description,
            depends_on=deps,
            priority=priority,
        )
        plan.nodes.append(node)
        self._recompute(plan)
        self._dynamic_added_total += 1
        self._logger.info(
            "DynamicNodeManager.append_node: new_id=%s agent=%s deps=%s total_nodes=%d",
            new_id, agent_slug, deps, len(plan.nodes),
        )
        return node

    def insert_before(
        self,
        plan: DagPlan,
        target_node_id: str,
        *,
        agent_slug: str,
        description: str,
        task_description: str | None = None,
    ) -> DagNode | None:
        target = plan.node_map.get(target_node_id)
        if target is None:
            self._logger.warning("DynamicNodeManager.insert_before: target not found %s", target_node_id)
            return None

        new_id = f"dyn_{uuid.uuid4().hex[:8]}"
        node = DagNode(
            node_id=new_id,
            agent_slug=agent_slug,
            description=description,
            task_description=task_description,
            depends_on=list(target.depends_on),
        )

        new_nodes: list[DagNode] = []
        inserted = False
        for n in plan.nodes:
            if n.node_id == target_node_id and not inserted:
                new_nodes.append(node)
                inserted = True
            new_nodes.append(n)

        target.depends_on = [new_id]
        plan.nodes = new_nodes
        self._recompute(plan)
        self._dynamic_added_total += 1
        return node

    def remove_node(
        self,
        plan: DagPlan,
        node_id: str,
    ) -> bool:
        if node_id not in plan.node_map:
            return False
        plan.nodes = [n for n in plan.nodes if n.node_id != node_id]
        for n in plan.nodes:
            n.depends_on = [d for d in n.depends_on if d != node_id]
        self._recompute(plan)
        self._logger.info("DynamicNodeManager.remove_node: removed %s, remaining=%d", node_id, len(plan.nodes))
        return True

    def count_dynamic_nodes(self) -> int:
        return self._dynamic_added_total

    def _all_node_ids(self, plan: DagPlan) -> list[str]:
        return [n.node_id for n in plan.nodes]

    @staticmethod
    def _recompute(plan: DagPlan) -> None:
        node_map = {n.node_id: n for n in plan.nodes}
        in_degree: dict[str, int] = dict.fromkeys(node_map, 0)
        adjacency: dict[str, list[str]] = {nid: [] for nid in node_map}
        for node in plan.nodes:
            for dep_id in node.depends_on:
                if dep_id in node_map:
                    adjacency[dep_id].append(node.node_id)
                    in_degree[node.node_id] += 1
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
        plan.waves = waves
        plan.estimated_total_waves = len(waves)

    def insert_after(
        self,
        plan: "DagPlan",
        target_node_id: str,
        *,
        agent_slug: str,
        description: str,
        **kwargs,
    ) -> "DagNode | None":
        """在 target_node 之后插入新节点 (depends_on = target_node_id)."""
        from agentportcore.engine.domain.entities.dag import DagNode as _DN
        target = plan.node_map.get(target_node_id)
        if target is None:
            return None
        new_id = f"dyn_{uuid.uuid4().hex[:8]}"
        new_node = _DN(
            node_id=new_id,
            agent_slug=agent_slug,
            description=description,
            depends_on=[target_node_id],
            **{k: v for k, v in kwargs.items() if k in _DN.model_fields},
        )
        plan.nodes.append(new_node)
        self._dynamic_added_total += 1
        return new_node

    def compute_waves(self, nodes: list["DagNode"]) -> list[list[str]]:
        """拓扑排序: 把 nodes 切成并行 waves."""
        ids = {n.node_id for n in nodes}
        waves: list[list[str]] = []
        remaining = set(ids)
        node_map = {n.node_id: n for n in nodes}
        while remaining:
            wave = []
            for nid in list(remaining):
                deps = set(getattr(node_map[nid], "depends_on", []) or [])
                if not (deps & remaining):
                    wave.append(nid)
            if not wave:
                wave = list(remaining)
            waves.append(wave)
            remaining -= set(wave)
        return waves

