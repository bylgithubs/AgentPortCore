from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.entities.flow import (
    FlowDefinition,
    FlowEdge,
    FlowNode,
    FlowNodeType,
)

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass
class FlowNodeResult:
    node_id: str
    success: bool
    output: Any = None
    error: str | None = None
    duration_ms: float = 0.0


@dataclass
class FlowRunState:
    flow_id: str
    current_node_id: str = ""
    completed_nodes: dict[str, FlowNodeResult] = field(default_factory=dict)
    variable_store: dict[str, Any] = field(default_factory=dict)
    failed: bool = False
    error_message: str | None = None
    step_count: int = 0


@dataclass
class FlowRunUseCase:
    flow: FlowDefinition
    agent_executor: Callable[[str, dict[str, Any]], Any] | None = None

    def validate(self) -> list[str]:
        return self.flow.validate()

    def initial_state(self) -> FlowRunState:
        return FlowRunState(flow_id=self.flow.flow_id, current_node_id=self.flow.start_node_id)

    def _resolve_condition(self, edge: FlowEdge, state: FlowRunState) -> bool:
        if not edge.condition:
            return True
        try:
            local_vars = {**state.variable_store}
            local_vars["store"] = state.variable_store
            local_vars["results"] = {nid: r.output for nid, r in state.completed_nodes.items()}
            return bool(eval(edge.condition, {"__builtins__": {}}, local_vars))
        except Exception:
            return False

    def select_next_edges(self, node_id: str, state: FlowRunState) -> list[FlowEdge]:
        out_edges = self.flow.successors(node_id)
        if not out_edges:
            return []
        if len(out_edges) == 1 and out_edges[0].condition is None:
            return out_edges
        matched = [e for e in out_edges if self._resolve_condition(e, state)]
        return matched

    def _build_node_input(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        prev_outputs: dict[str, Any] = {}
        for edge in self.flow.predecessors(node.node_id):
            if edge.from_node in state.completed_nodes:
                prev_outputs[edge.from_node] = state.completed_nodes[edge.from_node].output
        return {
            "previous_outputs": prev_outputs,
            "store": state.variable_store,
            "flow_id": self.flow.flow_id,
            "node_id": node.node_id,
        }

    def execute_node(self, node_id: str, state: FlowRunState) -> FlowNodeResult:
        import time

        node = self.flow.node_map.get(node_id)
        if node is None:
            return FlowNodeResult(
                node_id=node_id, success=False, error=f"node '{node_id}' not in flow", duration_ms=0.0
            )

        start = time.monotonic()
        node_input = self._build_node_input(node, state)
        state.step_count += 1

        try:
            if node.node_type == FlowNodeType.AGENT:
                if self.agent_executor is None:
                    raise RuntimeError("agent_executor not configured")
                output = self.agent_executor(node.agent_slug, node_input)
            elif node.node_type == FlowNodeType.CODE:
                if node.code_callable is not None:
                    output = node.code_callable(node_input)
                else:
                    output = {"message": f"code_handler '{node.code_handler}' placeholder"}
            elif node.node_type == FlowNodeType.PARALLEL:
                results: dict[str, Any] = {}
                for pid in node.parallel_node_ids:
                    sub = self.execute_node(pid, state)
                    results[pid] = sub.output if sub.success else None
                output = results
            elif node.node_type == FlowNodeType.START:
                output = {"message": "flow started", "input": node_input}
            elif node.node_type == FlowNodeType.END:
                output = {"message": "flow completed", "final_store": state.variable_store.copy()}
            elif node.node_type == FlowNodeType.CONDITION:
                output = {"evaluated": True, "expression": node.condition_expr}
            else:
                output = None

            if isinstance(output, dict):
                state.variable_store.update({f"node_{node.node_id}_output": output})

            duration = (time.monotonic() - start) * 1000
            return FlowNodeResult(node_id=node_id, success=True, output=output, duration_ms=duration)

        except Exception as exc:
            duration = (time.monotonic() - start) * 1000
            return FlowNodeResult(node_id=node_id, success=False, error=str(exc), duration_ms=duration)

    def run_sync(self) -> FlowRunState:
        state = self.initial_state()
        current = self.flow.start_node_id
        visited: set[str] = set()

        while current and current not in visited:
            visited.add(current)
            result = self.execute_node(current, state)
            state.completed_nodes[current] = result

            if not result.success:
                state.failed = True
                state.error_message = result.error
                fallback_edge = None
                for e in self.flow.successors(current):
                    if e.fallback:
                        fallback_edge = e
                        break
                if fallback_edge and fallback_edge.fallback in self.flow.node_map:
                    current = fallback_edge.fallback
                    continue
                break

            if current == self.flow.end_node_id:
                break

            next_edges = self.select_next_edges(current, state)
            if not next_edges:
                break
            if len(next_edges) == 1:
                current = next_edges[0].to_node
            else:
                parallel_targets = [e.to_node for e in next_edges]
                for target in parallel_targets:
                    sub_result = self.execute_node(target, state)
                    state.completed_nodes[target] = sub_result
                    visited.add(target)
                self.flow.successors(self.flow.end_node_id)
                merge_candidates: list[str] = []
                for target in parallel_targets:
                    merge_candidates.extend(e.to_node for e in self.flow.successors(target))
                seen: set[str] = set()
                for candidate in merge_candidates:
                    if candidate in seen or candidate in visited:
                        continue
                    seen.add(candidate)
                    current = candidate
                    break
                else:
                    break

        return state
