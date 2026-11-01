"""Phase 22: PlanTree — 递归子计划统一视图.

解决的问题:
  Phase 1-17 SubAgent 嵌套是"扁平隔离" —— 父 Plan 看不到子 Plan 内部的 Wave/CausalGraph/Replan 细节,
  DeltaCheckpoint 不覆盖嵌套, PlanMemory 不吸收嵌套经验.

PlanTree 统一父子 Plan 的:
  - 执行视图: 递归 SupervisorLoop 驱动 (max_depth=3 硬限制)
  - 持久化: Phase 17 DeltaCheckpoint 统一存储 (run_id + sub_plan_path 区分)
  - 回放: Phase 17 DeltaCheckpoint 统一回放
  - 经验收集: Phase 5 PlanMemory 统一经验收集 (父子一起)

与 LangGraph Subgraph 的关系:
  LangGraph Subgraph = 编译时合并 StateGraph
  PlanTree = 运行时递归调度 —— 不做编译时合并, 保持父子 Plan 独立可替换

Settings:
  enable_plan_tree=False (默认)
  plan_tree_max_depth=3
  plan_tree_delta_unified_checkpoint=True
  plan_tree_memory_unified_collection=True
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger


@dataclass
class PlanTreeNode:
    """Phase 22: PlanTree 节点 —— 可以是 DagNode, 也可以是嵌套的子 Plan."""
    node_id: str
    node_type: Literal["dag_node", "sub_plan"] = "dag_node"
    dag_node: Any | None = None
    sub_plan_id: str | None = None
    parent_plan_id: str | None = None
    children: list[str] = field(default_factory=list)
    depth: int = 0
    sub_plan_path: str = ""

    @property
    def is_sub_plan(self) -> bool:
        return self.node_type == "sub_plan"


@dataclass
class PlanTree:
    """Phase 22: 递归子计划统一视图 —— 向上兼容 DagPlan."""
    tree_id: str = ""
    root_plan: Any = None
    root_causal_graph: Any | None = None
    nodes: dict[str, PlanTreeNode] = field(default_factory=dict)
    plan_ids: set[str] = field(default_factory=set)
    depth: int = 0
    max_depth: int = 3
    leaf_plan_ids: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)

    @classmethod
    def from_dag_plan(cls, dag_plan: Any, *, max_depth: int = 3) -> "PlanTree":
        """Phase 22: DagPlan → PlanTree 初始化 —— 单层树, 无子 Plan."""
        plan_id = getattr(dag_plan, "plan_id", None) or f"root_{id(dag_plan)}"
        tree = cls(root_plan=dag_plan, tree_id=plan_id, max_depth=max_depth)
        tree.plan_ids.add(plan_id)

        plan_node = PlanTreeNode(
            node_id=plan_id,
            node_type="sub_plan",
            sub_plan_id=plan_id,
            parent_plan_id=None,
            depth=0,
            sub_plan_path=plan_id,
        )
        tree.nodes[plan_id] = plan_node

        for n in getattr(dag_plan, "nodes", []) or []:
            nid = getattr(n, "node_id", "")
            tree.nodes[nid] = PlanTreeNode(
                node_id=nid,
                node_type="dag_node",
                dag_node=n,
                parent_plan_id=plan_id,
                depth=1,
                sub_plan_path=f"{plan_id}.{nid}",
            )
            plan_node.children.append(nid)

        return tree

    def add_sub_plan(
        self,
        parent_node_id: str,
        sub_plan: Any,
    ) -> str:
        """Phase 22: 将子 Plan 挂载到父节点, 返回 sub_plan_id.

        Circuit breaker: 深度检查 + 重复挂载检查.
        """
        s = self._get_settings()
        max_depth = getattr(s, "plan_tree_max_depth", self.max_depth) if s else self.max_depth

        if parent_node_id not in self.nodes:
            raise ValueError(f"parent_node '{parent_node_id}' not in PlanTree")

        parent = self.nodes[parent_node_id]
        current_depth = parent.depth + 1

        if current_depth > max_depth:
            raise RecursionError(
                f"PlanTree max_depth={max_depth} reached — refusing to mount sub_plan under '{parent_node_id}'"
            )

        sub_plan_id = getattr(sub_plan, "plan_id", None) or f"sub_{id(sub_plan)}"
        if sub_plan_id in self.plan_ids:
            logger.warning("PlanTree sub_plan '%s' already mounted, skipping", sub_plan_id)
            return sub_plan_id

        parent.children.append(sub_plan_id)
        self.plan_ids.add(sub_plan_id)

        sub_plan_node = PlanTreeNode(
            node_id=sub_plan_id,
            node_type="sub_plan",
            sub_plan_id=sub_plan_id,
            parent_plan_id=parent_node_id,
            depth=current_depth,
            sub_plan_path=f"{parent.sub_plan_path}.{sub_plan_id}",
        )
        self.nodes[sub_plan_id] = sub_plan_node

        for n in getattr(sub_plan, "nodes", []) or []:
            nid = getattr(n, "node_id", "")
            self.nodes[nid] = PlanTreeNode(
                node_id=nid,
                node_type="dag_node",
                dag_node=n,
                parent_plan_id=sub_plan_id,
                depth=current_depth + 1,
                sub_plan_path=f"{sub_plan_node.sub_plan_path}.{nid}",
            )
            sub_plan_node.children.append(nid)

        self.depth = max(self.depth, current_depth)
        self._update_leaf_plans()
        return sub_plan_id

    def _update_leaf_plans(self) -> None:
        self.leaf_plan_ids = [
            nid for nid, node in self.nodes.items()
            if node.node_type == "sub_plan" and not node.children
        ]

    def flatten_for_execution(self) -> Any:
        """Phase 22: 将 PlanTree 展开为扁平 DagPlan —— 供 Phase 19 PlanCompiler 编译.

        策略: 子 Plan 的所有节点重新编号为 "{parent_plan_id}_{orig_node_id}"
        depends_on 引用保留 (但也加前缀).
        """
        import copy as _copy
        try:
            from agentportcore.engine.domain.entities.dag import DagPlan, DagNode
        except Exception:
            return None

        all_nodes: list[DagNode] = []
        node_rename_map: dict[str, str] = {}

        for nid, node in self.nodes.items():
            if node.node_type != "dag_node" or node.dag_node is None:
                continue
            parent_plan_id = node.parent_plan_id or ""
            if parent_plan_id:
                new_nid = f"{parent_plan_id}_{node.dag_node.node_id}"
            else:
                new_nid = node.dag_node.node_id
            node_rename_map[node.dag_node.node_id] = new_nid

        for nid, node in self.nodes.items():
            if node.node_type != "dag_node" or node.dag_node is None:
                continue
            new_node = _copy.deepcopy(node.dag_node)
            new_node.node_id = node_rename_map[node.dag_node.node_id]
            new_node.depends_on = [
                node_rename_map.get(d, d) for d in (new_node.depends_on or [])
            ]
            all_nodes.append(new_node)

        flat_plan = DagPlan(nodes=all_nodes)
        flat_plan.waves = self._compute_waves(all_nodes)
        flat_plan.estimated_total_waves = len(flat_plan.waves)
        return flat_plan

    @staticmethod
    def _compute_waves(nodes: list[Any]) -> list[list[str]]:
        from collections import defaultdict, deque
        adj: dict[str, list[str]] = defaultdict(list)
        indeg: dict[str, int] = {}
        node_map = {n.node_id: n for n in nodes}
        for nid, n in node_map.items():
            deps = getattr(n, "depends_on", []) or []
            indeg[nid] = len(deps)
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
        return waves

    def get_path(self, node_id: str) -> str:
        node = self.nodes.get(node_id)
        if node is None:
            return node_id
        return node.sub_plan_path

    def collect_all_dag_nodes(self) -> list[Any]:
        return [n.dag_node for n in self.nodes.values() if n.node_type == "dag_node" and n.dag_node is not None]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tree_id": self.tree_id,
            "depth": self.depth,
            "max_depth": self.max_depth,
            "plan_ids": sorted(self.plan_ids),
            "leaf_plan_ids": self.leaf_plan_ids,
            "node_count": len(self.nodes),
            "dag_node_count": sum(1 for n in self.nodes.values() if n.node_type == "dag_node"),
        }

    @staticmethod
    def _get_settings() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings
            return get_settings()
        except Exception:
            return None