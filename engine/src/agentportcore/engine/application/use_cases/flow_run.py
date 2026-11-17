from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.entities.flow import (
    FlowDefinition,
    FlowEdge,
    FlowNode,
    FlowNodeType,
)
from agentportcore.engine.domain.entities.task_result import task_result_to_text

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
    run_id: str = field(default_factory=lambda: f"flow_run_{uuid.uuid4().hex[:12]}")
    current_node_id: str = ""
    completed_nodes: dict[str, FlowNodeResult] = field(default_factory=dict)
    variable_store: dict[str, Any] = field(default_factory=dict)
    failed: bool = False
    cancelled: bool = False
    error_message: str | None = None
    step_count: int = 0
    dag_plan: Any = None
    dag_results: dict[str, Any] = field(default_factory=dict)
    gate_result: Any = None
    approval_result: Any = None


@dataclass
class FlowRunUseCase:
    flow: FlowDefinition
    agent_executor: Callable[[str, dict[str, Any]], Any] | None = None
    run_id: str | None = None

    def validate(self) -> list[str]:
        return self.flow.validate()

    def initial_state(self) -> FlowRunState:
        return FlowRunState(
            flow_id=self.flow.flow_id,
            current_node_id=self.flow.start_node_id,
            run_id=self.run_id or f"flow_run_{uuid.uuid4().hex[:12]}",
        )

    def _resolve_condition(self, edge: FlowEdge, state: FlowRunState) -> bool:
        if not edge.condition:
            return True
        cond = edge.condition.strip()
        prev_result = state.completed_nodes.get(edge.from_node)
        prev_output = prev_result.output if prev_result else {}
        if isinstance(prev_output, dict):
            prev_status = prev_output.get("status")
            if isinstance(prev_status, str) and prev_status.lower() == cond.lower():
                return True
        try:
            local_vars = {**state.variable_store}
            local_vars["store"] = state.variable_store
            local_vars["results"] = {nid: r.output for nid, r in state.completed_nodes.items()}
            return bool(eval(cond, {"__builtins__": {}}, local_vars))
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

    async def execute_node(self, node_id: str, state: FlowRunState) -> FlowNodeResult:
        from agentportcore.engine.application.deps import event_bus

        node = self.flow.node_map.get(node_id)
        if node is None:
            return FlowNodeResult(
                node_id=node_id, success=False, error=f"node '{node_id}' not in flow", duration_ms=0.0
            )

        start = time.monotonic()
        node_input = self._build_node_input(node, state)
        state.step_count += 1

        try:
            await event_bus.publish(state.run_id, "flow_node_started", {
                "node_id": node_id,
                "node_type": str(node.node_type),
                "flow_id": self.flow.flow_id,
            })

            output: Any = None

            if node.node_type == FlowNodeType.AGENT:
                if self.agent_executor is None:
                    raise RuntimeError("agent_executor not configured")
                result = self.agent_executor(node.agent_slug, node_input)
                output = await result if hasattr(result, "__await__") else result

            elif node.node_type == FlowNodeType.CODE:
                if node.code_callable is not None:
                    result = node.code_callable(node_input)
                    output = await result if hasattr(result, "__await__") else result
                else:
                    output = {"message": f"code_handler '{node.code_handler}' placeholder"}

            elif node.node_type == FlowNodeType.PARALLEL:
                results: dict[str, Any] = {}
                for pid in node.parallel_node_ids:
                    sub = await self.execute_node(pid, state)
                    results[pid] = sub.output if sub.success else None
                output = results

            elif node.node_type == FlowNodeType.START:
                output = await self._execute_start_node(node, state)

            elif node.node_type == FlowNodeType.END:
                output = {"message": "flow completed", "final_store": state.variable_store.copy()}

            elif node.node_type == FlowNodeType.CONDITION:
                output = {"evaluated": True, "expression": node.condition_expr}

            elif node.node_type == FlowNodeType.PLAN:
                output = await self._execute_plan_node(node, state)

            elif node.node_type == FlowNodeType.SECURITY_GATE:
                output = await self._execute_security_gate_node(node, state)

            elif node.node_type == FlowNodeType.APPROVAL:
                output = await self._execute_approval_node(node, state)

            elif node.node_type == FlowNodeType.EXECUTE:
                output = await self._execute_execute_node(node, state)

            elif node.node_type == FlowNodeType.SLA:
                output = await self._execute_sla_node(node, state)

            elif node.node_type == FlowNodeType.CLOSURE:
                output = await self._execute_closure_node(node, state)

            elif node.node_type == FlowNodeType.SUBFLOW:
                output = await self._execute_subflow_node(node, state)

            else:
                output = None

            if isinstance(output, dict):
                state.variable_store.update({f"node_{node.node_id}_output": output})

            duration = (time.monotonic() - start) * 1000
            await event_bus.publish(state.run_id, "flow_node_completed", {
                "node_id": node_id,
                "node_type": str(node.node_type),
                "flow_id": self.flow.flow_id,
                "duration_ms": duration,
                "output": output if isinstance(output, dict) else None,
            })
            return FlowNodeResult(node_id=node_id, success=True, output=output, duration_ms=duration)

        except Exception as exc:
            duration = (time.monotonic() - start) * 1000
            await event_bus.publish(state.run_id, "flow_node_failed", {
                "node_id": node_id,
                "node_type": str(node.node_type),
                "flow_id": self.flow.flow_id,
                "error": str(exc),
                "duration_ms": duration,
            })
            return FlowNodeResult(node_id=node_id, success=False, error=str(exc), duration_ms=duration)

    async def _execute_start_node(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        uid = node.metadata.get("uid") or state.variable_store.get("uid", "anonymous")
        project_id = node.metadata.get("project_id") or state.variable_store.get("project_id")
        thread_id = node.metadata.get("thread_id") or state.variable_store.get("thread_id")
        user_query = node.metadata.get("user_query") or state.variable_store.get("user_query", "")

        try:
            from agentportcore.engine.domain.dynamic.services.sla_monitor import (
                SlaConfig,
                SlaMonitor,
                get_sla_monitor,
                register_sla_monitor,
            )

            if get_sla_monitor(state.run_id) is None:
                timeout_seconds = node.metadata.get("sla_timeout_seconds", 300)
                sla_config = SlaConfig(timeout_seconds=timeout_seconds, on_timeout="degrade")
                monitor = SlaMonitor(run_id=state.run_id, sla_config=sla_config)
                register_sla_monitor(state.run_id, monitor)
                await monitor.start()
        except Exception:
            pass

        try:
            from agentportcore.engine.application.deps import security_gateway

            security_result = await security_gateway.verify_four_layer_gate(
                uid=uid or "anonymous",
                project_id=project_id,
                thread_id=thread_id,
                run_id=None,
            )
        except Exception:
            security_result = None

        if security_result is not None and not security_result.passed:
            state.failed = True
            state.error_message = (
                f"Security check failed at level {security_result.level}"
            )
            return {
                "message": "flow blocked by security gate",
                "gate_passed": False,
                "gate_level": security_result.level,
                "run_id": state.run_id,
            }

        return {
            "message": "flow started",
            "gate_passed": True,
            "run_id": state.run_id,
            "user_query": user_query,
        }

    async def _execute_plan_node(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        from agentportcore.engine.application.use_cases.dag_plan import build_plan_tiered

        user_query = node.metadata.get("user_query")
        if not user_query:
            for r in state.completed_nodes.values():
                if isinstance(r.output, dict) and r.output.get("user_query"):
                    user_query = r.output["user_query"]
                    break
        if not user_query:
            user_query = state.variable_store.get("user_query", "")

        complexity_level = node.metadata.get("complexity_level", "L2")
        plan_type = node.metadata.get("plan_type", "research")
        primary_agent = node.agent_slug or node.metadata.get("primary_agent", "ChatbotAgent")

        result = await build_plan_tiered(
            user_query=user_query,
            complexity_level=complexity_level,
            plan_type=plan_type,
            primary_agent=primary_agent,
            strict_compile=True,
        )
        state.dag_plan = result["plan"]
        return {
            "plan_source": result["source"],
            "matched_plan_id": result.get("matched_plan_id"),
            "similarity": result.get("similarity"),
            "node_count": len(result["plan"].nodes),
        }

    async def _execute_security_gate_node(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        from agentportcore.engine.domain.dynamic.services.workflow_nodes import security_gate_node

        dag_plan = state.dag_plan
        if dag_plan is None:
            return {"risk_level": "LOW", "assessments": [], "reason": "no dag_plan available"}

        result = await security_gate_node(
            run_id=state.run_id,
            dag_plan=dag_plan,
        )
        state.gate_result = result
        return {
            "risk_level": result.risk_level,
            "assessments": [a.to_dict() if hasattr(a, "to_dict") else str(a) for a in result.assessments],
        }

    async def _execute_approval_node(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        from agentportcore.engine.domain.dynamic.services.workflow_nodes import approval_node

        gate_result = state.gate_result
        risk_level = gate_result.risk_level if gate_result else "LOW"

        if node.metadata.get("force_reject"):
            state.approval_result = {"status": "rejected", "risk_level": risk_level}
            return {"status": "rejected", "risk_level": risk_level, "auto": True}

        auto_approve = node.metadata.get("auto_approve", False)
        if auto_approve:
            state.approval_result = {"status": "approved", "risk_level": risk_level}
            return {"status": "approved", "risk_level": risk_level, "auto": True}

        result = await approval_node(
            run_id=state.run_id,
            risk_level=risk_level,
        )
        state.approval_result = {"status": result.status, "risk_level": risk_level}
        return {
            "status": result.status,
            "risk_level": risk_level,
            "auto": result.auto,
            "request_id": result.request_id,
        }

    async def _execute_execute_node(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        dag_plan = state.dag_plan
        if dag_plan is None:
            return {"message": "no dag_plan to execute", "status": "skipped"}

        from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan

        async def run_handler(dag_node: Any, inputs: dict) -> Any:
            if self.agent_executor is None:
                return {"agent_slug": dag_node.agent_slug, "status": "placeholder"}
            result = self.agent_executor(dag_node.agent_slug, {"inputs": inputs, "node": dag_node})
            return await result if hasattr(result, "__await__") else result

        results = await execute_dag_with_replan(
            run_id=state.run_id,
            plan=dag_plan,
            run_handler=run_handler,
            agent_context={"plan_type": "research", "complexity_level": "L2", "uid": state.variable_store.get("uid")},
        )
        state.dag_results = results
        return {"status": "completed", "results": results}

    async def _execute_sla_node(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        from agentportcore.engine.domain.dynamic.services.sla_monitor import (
            SlaConfig,
            SlaMonitor,
            get_sla_monitor,
            register_sla_monitor,
        )

        timeout_seconds = node.metadata.get("timeout_seconds", 300)
        on_timeout = node.metadata.get("on_timeout", "degrade")
        existing = get_sla_monitor(state.run_id)
        if existing is None:
            sla_config = SlaConfig(
                timeout_seconds=timeout_seconds,
                on_timeout=on_timeout,
            )
            monitor = SlaMonitor(run_id=state.run_id, sla_config=sla_config)
            register_sla_monitor(state.run_id, monitor)
            await monitor.start()
            return {"status": "started", "timeout_seconds": timeout_seconds, "on_timeout": on_timeout}
        return {"status": "already_running"}

    async def _execute_closure_node(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        from agentportcore.engine.domain.dynamic.services.sla_monitor import (
            get_sla_monitor,
            unregister_sla_monitor,
        )
        from agentportcore.engine.domain.dynamic.services.workflow_nodes import closure_node

        monitor = get_sla_monitor(state.run_id)
        if monitor is not None:
            try:
                await monitor.stop()
            except Exception:
                pass
            unregister_sla_monitor(state.run_id)

        final_output = None
        for r in state.completed_nodes.values():
            if isinstance(r.output, dict) and r.output.get("final_output"):
                final_output = r.output["final_output"]
                break

        if state.cancelled:
            run_status = "sla_timeout"
        elif state.failed:
            run_status = "failed"
        else:
            run_status = "completed"

        violations = ["SLA timeout exceeded"] if state.cancelled else None
        result = await closure_node(
            run_id=state.run_id,
            run_status=run_status,
            final_output=final_output,
            compliance_violations=violations,
        )
        return {"status": result.status, "violations": result.violations}

    async def _execute_subflow_node(self, node: FlowNode, state: FlowRunState) -> dict[str, Any]:
        from agentportcore.engine.domain.dynamic.services.subflow_executor import execute_subflow
        from agentportcore.engine.domain.entities.dag import SubflowNode

        subflow_id = node.metadata.get("subflow_id")
        if not subflow_id:
            raise RuntimeError(f"subflow node '{node.node_id}' missing subflow_id")

        subflow_node = SubflowNode(
            node_id=node.node_id,
            agent_slug=node.agent_slug or "subflow",
            depends_on=[],
            subflow_id=subflow_id,
        )
        plan_outputs = {nid: r.output for nid, r in state.completed_nodes.items()}
        result = await execute_subflow(
            node=subflow_node,
            plan_outputs=plan_outputs,
            blackboard=state.variable_store,
            parent_run_id=state.run_id,
        )
        return result

    async def run_async(self, initial_input: dict[str, Any] | None = None) -> FlowRunState:
        from agentportcore.engine.application.deps import event_bus

        state = self.initial_state()
        if initial_input:
            state.variable_store.update(initial_input)
            if "query" in initial_input:
                state.variable_store.setdefault("user_query", initial_input["query"])
            if "user_id" in initial_input:
                state.variable_store.setdefault("uid", initial_input["user_id"])

        await event_bus.publish(state.run_id, "flow_started", {
            "flow_id": self.flow.flow_id,
            "run_id": state.run_id,
            "initial_input": initial_input or {},
        })

        current = self.flow.start_node_id
        visited: set[str] = set()

        closure_node_id = self._find_closure_node_id()

        while current and current not in visited:
            visited.add(current)
            result = await self.execute_node(current, state)
            state.completed_nodes[current] = result

            if self._is_sla_timed_out(state.run_id):
                state.cancelled = True
                state.failed = False
                state.error_message = "SLA timeout exceeded"
                if closure_node_id and closure_node_id not in visited:
                    current = closure_node_id
                    continue
                break

            if state.failed:
                if closure_node_id and closure_node_id not in visited:
                    current = closure_node_id
                    continue
                break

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
                    sub_result = await self.execute_node(target, state)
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

        if state.failed:
            await event_bus.publish(state.run_id, "flow_failed", {
                "flow_id": self.flow.flow_id,
                "run_id": state.run_id,
                "error": state.error_message,
                "completed_nodes": list(state.completed_nodes.keys()),
            })
        elif state.cancelled:
            await event_bus.publish(state.run_id, "flow_cancelled", {
                "flow_id": self.flow.flow_id,
                "run_id": state.run_id,
                "reason": state.error_message,
            })
        else:
            await event_bus.publish(state.run_id, "flow_completed", {
                "flow_id": self.flow.flow_id,
                "run_id": state.run_id,
                "completed_nodes": list(state.completed_nodes.keys()),
                "step_count": state.step_count,
            })

        try:
            from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

            uid = state.variable_store.get("uid") or state.variable_store.get("user_id") or "default"
            user_query = state.variable_store.get("user_query", "")
            dag_run_result = None
            if state.dag_plan is not None:
                node_map = {n.node_id: n for n in getattr(state.dag_plan, "nodes", []) or []}
                ordered_node_ids: list[str] = []
                for wave in getattr(state.dag_plan, "waves", []) or []:
                    for nid in wave:
                        if nid not in ordered_node_ids:
                            ordered_node_ids.append(nid)
                for nid in node_map:
                    if nid not in ordered_node_ids:
                        ordered_node_ids.append(nid)
                steps = []
                for nid in ordered_node_ids:
                    node = node_map.get(nid)
                    if node is None:
                        continue
                    steps.append({
                        "node_id": nid,
                        "agent_slug": getattr(node, "agent_slug", ""),
                        "description": getattr(node, "description", "") or nid,
                        "result": task_result_to_text(state.dag_results.get(nid, "")),
                    })
                dag_run_result = {
                    "user_query": user_query,
                    "trigger": user_query,
                    "steps": steps,
                    "plan_graph": {
                        "plan_type": getattr(state.dag_plan, "plan_type", "dag"),
                        "complexity_level": getattr(state.dag_plan, "complexity_level", "L2"),
                        "nodes": [
                            {
                                "id": n.node_id,
                                "agent_slug": getattr(n, "agent_slug", ""),
                                "label": getattr(n, "description", "") or n.node_id,
                                "depends_on": list(getattr(n, "depends_on", []) or []),
                            }
                            for n in getattr(state.dag_plan, "nodes", []) or []
                        ],
                        "waves": [list(w) for w in getattr(state.dag_plan, "waves", []) or []],
                    },
                    "success": not state.failed,
                    "agent_slug": "flow_runner",
                }

            final_output = ""
            end_result = state.completed_nodes.get(self.flow.end_node_id)
            if end_result is not None:
                output = end_result.output
                if isinstance(output, str):
                    final_output = output[:2000]
                elif output is not None:
                    final_output = task_result_to_text(output)[:2000]

            run_result = {
                "conversation": [
                    {"role": "user", "content": str(user_query)},
                    {"role": "assistant", "content": final_output},
                ],
                "agent_slug": "flow_runner",
                "run_output": final_output,
            }
            await cognitive_orchestrator.consolidate_after_run(
                run_id=state.run_id,
                run_result=run_result,
                success=not state.failed and not state.cancelled,
                dag_run_result=dag_run_result,
                uid=uid,
            )
        except Exception as _mem_exc:
            logger.debug(f"flow_run {state.run_id} memory consolidation failed: {_mem_exc}")

        return state

    def _find_closure_node_id(self) -> str | None:
        for node in self.flow.nodes:
            if node.node_type == FlowNodeType.CLOSURE:
                return node.node_id
        return None

    def _is_sla_timed_out(self, run_id: str) -> bool:
        try:
            from agentportcore.engine.domain.dynamic.services.sla_monitor import get_sla_monitor

            monitor = get_sla_monitor(run_id)
            return monitor is not None and monitor.expired
        except Exception:
            return False