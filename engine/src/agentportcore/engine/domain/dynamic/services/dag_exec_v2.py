from __future__ import annotations

import logging
import time
from typing import Any

from agentportcore.engine.domain.dynamic.services.conditional_expr_engine import (
    ConditionalExpressionError,
    ConditionalExpressionEvaluator,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan, DagSession
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode


class DagExecutorV2:
    """融合 ExecutionMode 路由 + SubagentExecutor + Blackboard + Federation + Handoff 的 DAG 执行引擎.

    五种模式路由:
    - ISOLATED:      SubagentExecutor (独立 Sandbox, 幂等 child_thread_id, 工具裁剪)
    - COLLABORATIVE: Blackboard 读写, 平级共享
    - FEDERATED:     FederationRouter.route_node() 跨引擎调度
    - HANDOFF:       HandOffContext 序列化 → 传递给下一个 DagNode
    - CONDITIONAL:   ConditionalExpressionEvaluator 求值 → 分支选择
    """

    def __init__(
        self,
        *,
        blackboard: Any | None = None,
        subagent_executor: Any | None = None,
        federation_router: Any | None = None,
        handoff_serializer: Any | None = None,
        task_handler: Any | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._blackboard = blackboard
        self._subagent_executor = subagent_executor
        self._federation_router = federation_router
        self._handoff_serializer = handoff_serializer
        self._task_handler = task_handler
        self._conditional_eval = ConditionalExpressionEvaluator()
        self._logger = logger or logging.getLogger(__name__)

    async def execute_wave(
        self,
        wave_nodes: list[DagNode],
        session: DagSession,
        context: dict[str, Any] | None = None,
    ) -> None:
        """执行一个 wave (并行分组)."""
        import asyncio

        ctx = context or {}
        if self._blackboard is not None:
            snapshot = self._blackboard.export_for_isolated_node()
            ctx.update(snapshot)

        tasks = []
        for node in wave_nodes:
            if node.execution_mode == ExecutionMode.CONDITIONAL:
                should_run = self._evaluate_conditional(node, ctx)
                if not should_run:
                    self._logger.info("Condition skipped node %s (expr=%s)", node.node_id, node.condition_expr)
                    node.status = "skipped"
                    continue

            tasks.append(self._execute_single_node(node, session, ctx))

        if tasks:
            await asyncio.gather(*tasks)

    async def _execute_single_node(
        self,
        node: DagNode,
        session: DagSession,
        context: dict[str, Any],
    ) -> None:
        start = time.monotonic()
        node.status = "running"

        try:
            output: Any = None

            if node.execution_mode == ExecutionMode.ISOLATED and self._subagent_executor is not None:
                parent_run = type("Run", (), {
                    "id": session.dag_thread_id,
                    "conversation_thread_id": session.dag_thread_id,
                    "run_type": None,
                    "created_by_run_id": None,
                })()
                result = await self._subagent_executor.execute_isolated(
                    node=node,
                    parent_run=parent_run,
                    config_instance=type("Inst", (), {"instance_id": node.config_instance_id})(),
                    blackboard_snapshot=context,
                )
                node.thread_id = result.child_thread_id
                node.result = result.output
                node.status = "completed" if result.succeeded else "failed"

            elif node.execution_mode == ExecutionMode.FEDERATED and self._federation_router is not None:
                ep = self._federation_router.route_node(node.node_id, node.agent_slug)
                if ep is None:
                    raise RuntimeError(f"no healthy federation endpoint for {node.agent_slug}")
                node.result = {"federated_to": ep.engine_id, "agent_slug": node.agent_slug}
                node.status = "federated"

            elif node.execution_mode == ExecutionMode.HANDOFF:
                handoff = self._serialize_handoff(context, node)
                node.result = handoff
                node.status = "handoff_ready"

            elif self._task_handler is not None:
                output = await self._task_handler(node.node_id)
                node.result = output
                node.status = "completed"
            else:
                node.status = "completed"

            if self._blackboard is not None and node.result is not None:
                key = node.output_key or f"{node.node_id}_result"
                self._blackboard.write(
                    run_id=session.dag_thread_id,
                    key=key,
                    value=node.result,
                    writer=node.node_id,
                )

        except Exception as exc:
            self._logger.error("Node %s failed: %s", node.node_id, exc)
            node.status = "failed"
            node.error = str(exc)

        node.latency_ms = (time.monotonic() - start) * 1000

    def _evaluate_conditional(self, node: DagNode, context: dict[str, Any]) -> bool:
        if not node.condition_expr:
            return True
        try:
            result = self._conditional_eval.evaluate(node.condition_expr, context)
            return bool(result)
        except ConditionalExpressionError as exc:
            self._logger.warning("Condition eval failed for node %s: %s", node.node_id, exc)
            return False

    def _serialize_handoff(self, context: dict[str, Any], node: DagNode) -> dict[str, Any]:
        import json

        payload = {
            "handoff_from": node.node_id,
            "agent_slug": node.agent_slug,
            "context_keys": list(context.keys()),
            "context": context,
            "timestamp": time.time(),
        }
        try:
            json.dumps(payload, default=str)
            return payload
        except TypeError:
            return {"handoff_from": node.node_id, "context_keys": list(context.keys()), "timestamp": time.time()}