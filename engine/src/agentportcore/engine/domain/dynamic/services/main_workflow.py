"""Phase 1 (Workflow-Led): MainWorkflowBuilder — 主 Workflow 固定 7 节点骨架.

固定骨架 (确定性外壳):
  START -> SECURITY_GATE(guardian) -> PLAN(kernel planner) ->
  APPROVAL(guardian, conditional) -> EXECUTE(kernel dispatch) ->
  SLA(guardian) -> CLOSURE(guardian) -> END

外壳节点均为 outer scope, 内核 DagPlan 节点均为 kernel scope.
"""
from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.entities.flow import (
    FlowDefinition,
    FlowEdge,
    FlowNode,
    FlowNodeType,
)


class MainWorkflowBuilder:
    """构建主 Workflow 固定骨架."""

    FLOW_ID = "main_workflow_v1"
    FLOW_NAME = "Workflow-Led Main Orchestration"

    def build(self, *, approval_required: bool = True) -> FlowDefinition:
        nodes = [
            FlowNode(
                node_id="start",
                node_type=FlowNodeType.START,
                scope="outer",
                label="开始",
            ),
            FlowNode(
                node_id="security_gate",
                node_type=FlowNodeType.SECURITY_GATE,
                scope="outer",
                is_guardian=True,
                label="安全合规门禁",
                metadata={"checks": ["policy", "pii", "governance"]},
            ),
            FlowNode(
                node_id="plan",
                node_type=FlowNodeType.PLAN,
                scope="outer",
                label="规划 (内核 Planner)",
                metadata={"planner_mode": "tiered"},
            ),
            FlowNode(
                node_id="approval",
                node_type=FlowNodeType.APPROVAL,
                scope="outer",
                is_guardian=True,
                label="人工审批",
                metadata={"conditional": True, "requires_approval": approval_required},
            ),
            FlowNode(
                node_id="execute",
                node_type=FlowNodeType.EXECUTE,
                scope="outer",
                label="执行内核 DagPlan",
                metadata={"dispatch": "kernel"},
            ),
            FlowNode(
                node_id="sla",
                node_type=FlowNodeType.SLA,
                scope="outer",
                is_guardian=True,
                label="SLA 守护",
                metadata={"monitor": "cost_latency"},
            ),
            FlowNode(
                node_id="closure",
                node_type=FlowNodeType.CLOSURE,
                scope="outer",
                is_guardian=True,
                label="合规闭环",
                metadata={"actions": ["audit", "feedback", "plan_store"]},
            ),
            FlowNode(
                node_id="end",
                node_type=FlowNodeType.END,
                scope="outer",
                label="结束",
            ),
        ]

        edges = [
            FlowEdge("start", "security_gate"),
            FlowEdge("security_gate", "plan"),
            FlowEdge("plan", "approval"),
            FlowEdge("approval", "execute", condition="approved"),
            FlowEdge("approval", "end", condition="rejected"),
            FlowEdge("execute", "sla"),
            FlowEdge("sla", "closure"),
            FlowEdge("closure", "end"),
        ]

        return FlowDefinition(
            flow_id=self.FLOW_ID,
            name=self.FLOW_NAME,
            nodes=nodes,
            edges=edges,
            start_node_id="start",
            end_node_id="end",
            version="1.0.0",
            metadata={"architecture": "workflow_led", "skeleton": "fixed_7_node"},
        )

    def node_order(self) -> list[str]:
        return [
            "start",
            "security_gate",
            "plan",
            "approval",
            "execute",
            "sla",
            "closure",
            "end",
        ]


main_workflow_builder = MainWorkflowBuilder()


def get_default_main_workflow() -> FlowDefinition:
    return main_workflow_builder.build()


async def get_main_workflow(version: str | None = None) -> FlowDefinition:
    """优先从 PG 加载主 Workflow（支持热更新），失败则回退到内置骨架."""
    try:
        from agentportcore.engine.application.services.flow_loader import flow_loader

        return await flow_loader.load(MainWorkflowBuilder.FLOW_ID, version)
    except Exception:
        return main_workflow_builder.build()