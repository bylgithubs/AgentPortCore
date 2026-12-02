"""主 Workflow 固定骨架 (确定性外壳).

固定骨架 (确定性外壳):
  trigger(START) -> plan(PLAN) -> security_gate(SECURITY_GATE) ->
  approval(APPROVAL) -> execute(EXECUTE) -> closure(CLOSURE) -> end(END)

  sla_monitor(SLA, is_guardian=True) 为后台守护节点, 不在主链路 edges 中.

外壳节点均为 outer scope, 内核 DagPlan 节点均为 kernel scope.
"""
from __future__ import annotations

from agentportcore.engine.domain.entities.flow import (
    FlowDefinition,
    FlowEdge,
    FlowNode,
    FlowNodeType,
)


class MainWorkflowBuilder:
    """构建主 Workflow 固定骨架."""

    FLOW_ID = "main_workflow"
    FLOW_NAME = "Workflow-Led Main Orchestration"

    def build(self, *, approval_required: bool = True) -> FlowDefinition:
        nodes = [
            FlowNode(
                node_id="trigger",
                node_type=FlowNodeType.START,
                scope="outer",
                label="触发",
            ),
            FlowNode(
                node_id="plan",
                node_type=FlowNodeType.PLAN,
                scope="outer",
                label="规划 (内核 Planner)",
                metadata={"planner_mode": "tiered"},
            ),
            FlowNode(
                node_id="security_gate",
                node_type=FlowNodeType.SECURITY_GATE,
                scope="outer",
                label="安全合规门禁",
                metadata={"checks": ["policy", "pii", "governance"]},
            ),
            FlowNode(
                node_id="approval",
                node_type=FlowNodeType.APPROVAL,
                scope="outer",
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
                node_id="sla_monitor",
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
            FlowEdge("trigger", "plan"),
            FlowEdge("plan", "security_gate"),
            FlowEdge("security_gate", "approval"),
            FlowEdge("approval", "execute", condition="approved"),
            FlowEdge("approval", "closure", condition="rejected|timeout"),
            FlowEdge("execute", "closure"),
            FlowEdge("closure", "end"),
        ]

        return FlowDefinition(
            flow_id=self.FLOW_ID,
            name=self.FLOW_NAME,
            nodes=nodes,
            edges=edges,
            start_node_id="trigger",
            end_node_id="end",
            version="1.0.0",
            metadata={"architecture": "workflow_led", "skeleton": "fixed_shell"},
        )

    def node_order(self) -> list[str]:
        return [
            "trigger",
            "plan",
            "security_gate",
            "approval",
            "execute",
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
