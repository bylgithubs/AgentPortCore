"""Phase 16: CausalGraph — 从 DAG 扩展到支持循环/条件/因果锚点的有向图.

核心设计: CausalGraph 向下兼容 DagPlan, 提供 to_dag_plan() 剥离扩展边.
LangGraph 原生支持 while-loop, 循环边通过 add_conditional_edges 实现.

约束:
- CONDITIONAL_LOOP 边 **不能形成无条件死循环** (LangGraph Pregel 运行时检测).
- CAUSES 边只影响执行顺序, 不影响拓扑校验.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Literal

CausalEdgeType = Literal["depends_on", "causes", "conditional_loop", "fallback"]


@dataclass
class CausalEdge:
    """Phase 16: CausalGraph 边.

    - depends_on: 标准 DAG 边 (拓扑序硬依赖).
    - causes: 语义因果锚点 (必须因果先于, 可存在环路).
    - conditional_loop: 条件循环 (重试 / 迭代).
    - fallback: 熔断/failure 降级路径.
    """
    edge_type: CausalEdgeType = "depends_on"
    from_node: str = ""
    to_node: str = ""
    condition_expr: str | None = None
    max_loops: int = field(default=2)
    loop_count: int = field(default=0)
    triggered_at: float | None = None


@dataclass
class CausalGraph:
    """Phase 16: 支持循环/条件/因果锚点的有向图, 向上兼容 DagPlan."""
    nodes: list[Any] = field(default_factory=list)
    causal_edges: list[CausalEdge] = field(default_factory=list)
    graph_version: int = field(default=1)
    created_at: float = field(default_factory=time.time)

    @property
    def depends_on_edges(self) -> list[CausalEdge]:
        return [e for e in self.causal_edges if e.edge_type == "depends_on"]

    @property
    def causes_edges(self) -> list[CausalEdge]:
        return [e for e in self.causal_edges if e.edge_type == "causes"]

    @property
    def loop_edges(self) -> list[CausalEdge]:
        return [e for e in self.causal_edges if e.edge_type == "conditional_loop"]

    @property
    def fallback_edges(self) -> list[CausalEdge]:
        return [e for e in self.causal_edges if e.edge_type == "fallback"]

    @property
    def node_ids(self) -> list[str]:
        return [getattr(n, "node_id", "") for n in self.nodes]

    @property
    def node_map(self) -> dict[str, Any]:
        return {getattr(n, "node_id", ""): n for n in self.nodes}

    def detect_cycles(self) -> CycleResult:
        """BUG-002: 检测循环并标记边类型."""
        return detect_cycles_with_edge_types(self)

    def to_dag_plan(self) -> Any:
        """向下兼容: 剥离 conditional_loop / fallback 扩展边, 转为纯 DAG 供 DagExecutorV2 使用."""
        try:
            from agentportcore.engine.domain.entities.dag import DagPlan
        except Exception:
            return None
        # DagPlan 构造需要 nodes + waves, 简化这里做最小化构造
        dag = DagPlan(nodes=list(self.nodes))
        # 从 depends_on 边重建 waves
        from collections import defaultdict, deque
        indeg: dict[str, int] = defaultdict(int)
        adj: dict[str, list[str]] = defaultdict(list)
        # 包含所有非条件、非 fallback 的边 (depends_on, feedback_loop, causal_anchor)
        for e in self.causal_edges:
            if e.edge_type in ("conditional_loop", "fallback"):
                continue
            adj[e.from_node].append(e.to_node)
        # 额外把 DagPlan depends_on 也纳入 (向下兼容)
        for e in self.depends_on_edges:
            if e.from_node not in adj or e.to_node not in adj[e.from_node]:
                adj[e.from_node].append(e.to_node)
            indeg[e.to_node] += 1
        # Kahn 拓扑排序
        queue: deque[str] = deque([nid for nid in self.node_ids if indeg[nid] == 0])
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
        dag.waves = waves
        dag.estimated_total_waves = len(waves)
        return dag

    def detect_unconditional_loop(self) -> list[list[str]]:
        """Phase 16: 检测无条件死循环 (排除 conditional_loop / fallback 边)."""
        adj: dict[str, list[str]] = defaultdict(list)
        # 包含所有非条件、非 fallback 边 (depends_on, feedback_loop, causal_anchor)
        for e in self.causal_edges:
            if e.edge_type in ("conditional_loop", "fallback"):
                continue
            adj[e.from_node].append(e.to_node)
        # 额外确保 depends_on_edges 也在 adj 里
        for e in self.depends_on_edges:
            if e.to_node not in adj.get(e.from_node, []):
                adj[e.from_node].append(e.to_node)
            adj[e.from_node].append(e.to_node)
        WHITE, GRAY, BLACK = 0, 1, 2
        color: dict[str, int] = {nid: WHITE for nid in self.node_ids}
        cycles: list[list[str]] = []

        def dfs(u: str, path: list[str]) -> None:
            color[u] = GRAY
            path.append(u)
            for v in adj[u]:
                if color.get(v, WHITE) == GRAY:
                    idx = path.index(v) if v in path else 0
                    cycles.append([*path[idx:], v])
                elif color.get(v, WHITE) == WHITE:
                    dfs(v, path)
            path.pop()
            color[u] = BLACK

        for nid in self.node_ids:
            if color[nid] == WHITE:
                dfs(nid, [])
        return cycles

    def build_adjacency(self, include: set[str] | None = None) -> dict[str, list[str]]:
        adj: dict[str, list[str]] = defaultdict(list)
        inc = include or {"depends_on", "causes"}
        for e in self.causal_edges:
            if e.edge_type in inc:
                adj[e.from_node].append(e.to_node)
        return adj
    # ── 便捷方法 ────────────────────────────────────────────
    def add_node(self, node: Any) -> None:
        if isinstance(node, str):
            node = type("_DummyNode", (), {"node_id": node})()
        if getattr(node, "node_id", "") not in {getattr(n, "node_id", "") for n in self.nodes}:
            self.nodes.append(node)

    def add_edge(
        self,
        from_node: str,
        to_node: str,
        edge_type: CausalEdgeType = "depends_on",
        *,
        condition_expr: str | None = None,
        max_loops: int = 2,
    ) -> CausalEdge:
        edge = CausalEdge(
            edge_type=edge_type,
            from_node=from_node,
            to_node=to_node,
            condition_expr=condition_expr,
            max_loops=max_loops,
        )
        self.causal_edges.append(edge)
        return edge

    def validate(self) -> list[str]:
        errors: list[str] = []
        node_ids = set(self.node_ids)
        for e in self.causal_edges:
            if e.from_node not in node_ids:
                errors.append(f"edge.from_node '{e.from_node}' not in graph nodes")
            if e.to_node not in node_ids:
                errors.append(f"edge.to_node '{e.to_node}' not in graph nodes")
            if e.edge_type == "conditional_loop" and not e.condition_expr:
                errors.append(f"conditional_loop edge {e.from_node}->{e.to_node} missing condition_expr")
        # 检测无条件死循环 (depends_on + causes)
        cycles = self.detect_unconditional_loop()
        if cycles:
            errors.append(f"unconditional cycle detected: {cycles}")
        return errors

@dataclass
class CycleResult:
    """Phase 16 + BUG-002: 循环检测结果, 区分合法 cond_loop 和非法 depends_on."""
    has_cycle: bool = False
    cycle_path: list[str] = field(default_factory=list)
    edge_types: list[str] = field(default_factory=list)

    @property
    def is_legal_cond_loop(self) -> bool:
        return self.has_cycle and all(t == "conditional_loop" for t in self.edge_types)


def detect_cycles_with_edge_types(cg: CausalGraph) -> CycleResult:
    """BUG-002: 检测循环并标记边类型, 区分合法 cond_loop 和非法 depends_on.

    算法: DFS 找环, 同时记录每条边的 edge_type.
    """
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {nid: WHITE for nid in cg.node_ids}
    parent_edge_type: dict[str, str | None] = {}
    result = CycleResult()

    adj: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for e in cg.causal_edges:
        adj[e.from_node].append((e.to_node, e.edge_type))

    def dfs(u: str, path: list[str]):
        color[u] = GRAY
        for v, etype in adj.get(u, []):
            if color.get(v, WHITE) == GRAY:
                idx = path.index(v) if v in path else -1
                if idx >= 0:
                    result.has_cycle = True
                    result.cycle_path = path[idx:] + [v]
                    result.edge_types = [parent_edge_type.get(n, "depends_on") for n in result.cycle_path[:-1]] + [etype]
                    return True
            elif color.get(v, WHITE) == WHITE:
                parent_edge_type[v] = etype
                if dfs(v, path + [u]):
                    return True
        color[u] = BLACK
        return False

    for nid in cg.node_ids:
        if color.get(nid, WHITE) == WHITE:
            if dfs(nid, []):
                break

    return result
