from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Callable

Scope = Literal["outer", "kernel"]

OUTER_ONLY_NODE_TYPES: set[FlowNodeType] = set()


class FlowNodeType(StrEnum):
    START = "start"
    END = "end"
    AGENT = "agent"
    CODE = "code"
    CONDITION = "condition"
    PARALLEL = "parallel"
    LOOP = "loop"
    PLAN = "plan"
    SECURITY_GATE = "security_gate"
    APPROVAL = "approval"
    EXECUTE = "execute"
    SLA = "sla"
    CLOSURE = "closure"
    SUBFLOW = "subflow"


OUTER_ONLY_NODE_TYPES.update(
    {
        FlowNodeType.PLAN,
        FlowNodeType.SECURITY_GATE,
        FlowNodeType.APPROVAL,
        FlowNodeType.EXECUTE,
        FlowNodeType.SLA,
        FlowNodeType.CLOSURE,
    }
)


@dataclass
class FlowEdge:
    from_node: str
    to_node: str
    condition: str | None = None
    fallback: str | None = None


@dataclass
class FlowNode:
    node_id: str
    node_type: FlowNodeType
    scope: Scope = "outer"
    is_guardian: bool = False
    label: str = ""
    agent_slug: str | None = None
    code_handler: str | None = None
    code_callable: Callable[[dict[str, Any]], Any] | None = None
    condition_expr: str | None = None
    parallel_node_ids: list[str] = field(default_factory=list)
    max_iterations: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.node_type == FlowNodeType.AGENT and not self.agent_slug:
            errors.append(f"FlowNode {self.node_id}: AGENT 类型必须提供 agent_slug")
        if self.node_type == FlowNodeType.CODE and not (self.code_handler or self.code_callable):
            errors.append(f"FlowNode {self.node_id}: CODE 类型必须提供 code_handler 或 code_callable")
        if self.node_type == FlowNodeType.PARALLEL and not self.parallel_node_ids:
            errors.append(f"FlowNode {self.node_id}: PARALLEL 类型必须提供 parallel_node_ids")
        if self.node_type == FlowNodeType.LOOP and self.max_iterations is not None and self.max_iterations <= 0:
            errors.append(f"FlowNode {self.node_id}: LOOP max_iterations 必须 > 0")
        if self.node_type in OUTER_ONLY_NODE_TYPES and self.scope != "outer":
            errors.append(f"FlowNode {self.node_id}: {self.node_type} 类型必须 scope='outer'")
        return errors


@dataclass
class FlowDefinition:
    flow_id: str
    name: str
    description: str = ""
    nodes: list[FlowNode] = field(default_factory=list)
    edges: list[FlowEdge] = field(default_factory=list)
    start_node_id: str = "start"
    end_node_id: str = "end"
    version: str = "1.0.0"
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def node_map(self) -> dict[str, FlowNode]:
        return {n.node_id: n for n in self.nodes}

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def edge_count(self) -> int:
        return len(self.edges)

    def validate(self) -> list[str]:
        errors: list[str] = []
        node_ids = {n.node_id for n in self.nodes}

        if self.start_node_id not in node_ids:
            errors.append(f"FlowDefinition {self.flow_id}: start_node_id '{self.start_node_id}' 未在 nodes 中定义")
        if self.end_node_id not in node_ids:
            errors.append(f"FlowDefinition {self.flow_id}: end_node_id '{self.end_node_id}' 未在 nodes 中定义")

        if not any(n.node_type == FlowNodeType.START for n in self.nodes):
            errors.append(f"FlowDefinition {self.flow_id}: 缺少 START 类型节点")
        if not any(n.node_type == FlowNodeType.END for n in self.nodes):
            errors.append(f"FlowDefinition {self.flow_id}: 缺少 END 类型节点")

        for node in self.nodes:
            errors.extend(node.validate())

        for edge in self.edges:
            if edge.from_node not in node_ids:
                errors.append(f"FlowDefinition {self.flow_id}: edge from_node '{edge.from_node}' 不存在")
            if edge.to_node not in node_ids:
                errors.append(f"FlowDefinition {self.flow_id}: edge to_node '{edge.to_node}' 不存在")

        for node_id in node_ids:
            if node_id == self.start_node_id:
                incoming = [e for e in self.edges if e.to_node == node_id]
                if incoming:
                    errors.append(f"FlowDefinition {self.flow_id}: START 节点 '{node_id}' 不应该有入边")
            if node_id == self.end_node_id:
                outgoing = [e for e in self.edges if e.from_node == node_id]
                if outgoing:
                    errors.append(f"FlowDefinition {self.flow_id}: END 节点 '{node_id}' 不应该有出边")

        guardian_ids = {n.node_id for n in self.nodes if n.is_guardian}
        for node in self.nodes:
            if node.is_guardian and node.scope != "outer":
                errors.append(
                    f"FlowDefinition {self.flow_id}: guardian 节点 '{node.node_id}' 必须 scope='outer'"
                )
        for edge in self.edges:
            if edge.from_node in guardian_ids:
                errors.append(
                    f"FlowDefinition {self.flow_id}: 守护节点 '{edge.from_node}' 不能作为 edge 源参与顺序链"
                )
            if edge.to_node in guardian_ids:
                errors.append(
                    f"FlowDefinition {self.flow_id}: 守护节点 '{edge.to_node}' 不能作为 edge 目标参与顺序链"
                )

        parallel_ids: set[str] = set()
        for node in self.nodes:
            if node.node_type == FlowNodeType.PARALLEL:
                parallel_ids.update(node.parallel_node_ids)
        for pid in parallel_ids:
            if pid not in node_ids:
                errors.append(f"FlowDefinition {self.flow_id}: PARALLEL 引用的 node '{pid}' 未定义")

        try:
            self.topological_order()
        except ValueError as exc:
            errors.append(f"FlowDefinition {self.flow_id}: {exc}")

        return errors

    def topological_order(self) -> list[str]:
        node_ids = [n.node_id for n in self.nodes]
        in_degree: dict[str, int] = dict.fromkeys(node_ids, 0)
        adj: dict[str, list[str]] = {nid: [] for nid in node_ids}

        for edge in self.edges:
            adj[edge.from_node].append(edge.to_node)
            in_degree[edge.to_node] += 1

        queue = [nid for nid in node_ids if in_degree[nid] == 0]
        result: list[str] = []

        while queue:
            current = queue.pop(0)
            result.append(current)
            for neighbor in adj[current]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(result) != len(node_ids):
            raise ValueError("graph contains a cycle")

        return result

    def node_order(self) -> list[str]:
        """返回节点的拓扑执行顺序 (与 MainWorkflowBuilder.node_order 语义对齐)."""
        return self.topological_order()

    def successors(self, node_id: str) -> list[FlowEdge]:
        return [e for e in self.edges if e.from_node == node_id]

    def predecessors(self, node_id: str) -> list[FlowEdge]:
        return [e for e in self.edges if e.to_node == node_id]

    def is_parallel_node(self, node_id: str) -> bool:
        node = self.node_map.get(node_id)
        return node is not None and node.node_type == FlowNodeType.PARALLEL
