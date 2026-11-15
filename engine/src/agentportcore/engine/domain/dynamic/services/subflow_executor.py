"""Phase 2 (Workflow-Led): 子流程 (SUBFLOW) 执行服务.

Plan 内核中的 SubflowNode 调用已注册的 FlowDefinition，
子流程作为独立 run 执行，结果回填到 DagPlan 的 output。
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from agentportcore.engine.domain.entities.dag import (
    SubflowCycleError,
    SubflowDepthExceededError,
    SubflowNode,
    validate_subflow_chain,
)


def build_subflow_input(
    node: SubflowNode,
    plan_outputs: dict[str, Any],
    blackboard: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """根据 input_mapping 将父 Plan 输出映射为子流程输入."""
    bb = blackboard or {}
    result: dict[str, Any] = {}
    for target_key, source_key in node.input_mapping.items():
        value = bb.get(source_key)
        if value is None:
            value = plan_outputs.get(source_key)
        result[target_key] = value
    return result


def parse_subflow_output(
    output_data: Any,
    output_key: str,
) -> Any:
    """从子流程输出中提取指定字段."""
    if output_key:
        if isinstance(output_data, dict):
            return output_data.get(output_key)
    return output_data


async def execute_subflow(
    *,
    node: SubflowNode,
    plan_outputs: dict[str, Any],
    blackboard: dict[str, Any] | None = None,
    visited_subflows: list[str] | None = None,
    parent_depth: int = 0,
    parent_run_id: str | None = None,
) -> dict[str, Any]:
    """执行子流程节点.

    Args:
        node: SubflowNode 实例
        plan_outputs: 父 Plan 已产出的节点输出
        blackboard: 共享黑板
        visited_subflows: 已访问的 subflow_id 列表（用于循环检测）
        parent_depth: 父流程嵌套深度
        parent_run_id: 父流程 run_id，用于事件命名空间隔离

    Returns:
        {"subflow_run_id": str, "output": Any, "status": str}
    """
    visited = list(visited_subflows or [])
    current_depth = parent_depth + 1

    validate_subflow_chain(node.subflow_id, visited, current_depth)
    visited.append(node.subflow_id)

    logger.info(
        f"[subflow] executing subflow_id={node.subflow_id} "
        f"depth={current_depth} node_id={node.node_id}"
    )

    subflow_input = build_subflow_input(node, plan_outputs, blackboard)

    try:
        from agentportcore.engine.application.services.flow_loader import flow_loader

        subflow_def = await flow_loader.load(node.subflow_id)
    except Exception as exc:
        logger.error(f"[subflow] failed to load subflow {node.subflow_id}: {exc}")
        raise

    subflow_run_id = f"subflow_{node.subflow_id}_{node.node_id}"

    try:
        from agentportcore.engine.infrastructure.event_bus.pg_event_bus import MemoryEventBus

        subflow_bus = MemoryEventBus()
        output_data = await _run_subflow_nodes(
            flow=subflow_def,
            input_data=subflow_input,
            subflow_run_id=subflow_run_id,
            parent_run_id=parent_run_id,
            visited_subflows=visited,
            current_depth=current_depth,
        )
        parsed_output = parse_subflow_output(output_data, node.output_key)
        logger.info(f"[subflow] completed subflow_id={node.subflow_id} status=success")
        return {
            "subflow_run_id": subflow_run_id,
            "parent_run_id": parent_run_id,
            "output": parsed_output,
            "status": "completed",
        }
    except (SubflowDepthExceededError, SubflowCycleError):
        raise
    except Exception as exc:
        logger.error(f"[subflow] execution failed subflow_id={node.subflow_id}: {exc}")
        return {
            "subflow_run_id": subflow_run_id,
            "parent_run_id": parent_run_id,
            "output": None,
            "status": "failed",
            "error": str(exc),
        }


async def _run_subflow_nodes(
    *,
    flow: Any,
    input_data: dict[str, Any],
    subflow_run_id: str,
    parent_run_id: str | None = None,
    visited_subflows: list[str] | None = None,
    current_depth: int = 1,
) -> Any:
    """简化子流程节点执行 — 遍历 nodes 按顺序执行（实际应调用 flow executor）.

    此为 Phase 2 基础实现，复用现有 flow executor 的节点执行逻辑。
    子流程事件同时发布到 parent_run_id（subflow namespace，操作台聚合）
    和 subflow_run_id（独立事件流，支持子流程展开查看）。
    """
    from agentportcore.engine.domain.entities.flow import FlowNodeType

    visited = list(visited_subflows or [])

    subflow_payload = {
        "subflow_run_id": subflow_run_id,
        "parent_run_id": parent_run_id,
        "flow_id": getattr(flow, "flow_id", None),
    }

    async def _publish_subflow_event(event_type: str, payload: dict) -> None:
        try:
            from agentportcore.engine.application.deps import event_bus

            if parent_run_id:
                await event_bus.publish(
                    parent_run_id,
                    event_type,
                    payload,
                    namespace="subflow",
                )
            await event_bus.publish(
                subflow_run_id,
                event_type,
                payload,
                namespace="subflow",
            )
        except Exception:
            pass

    await _publish_subflow_event("subflow_started", subflow_payload)

    last_output: Any = input_data
    for node in getattr(flow, "nodes", []):
        node_type = getattr(node, "node_type", None)
        if node_type == FlowNodeType.START:
            last_output = input_data
            continue
        if node_type == FlowNodeType.END:
            await _publish_subflow_event(
                "subflow_completed",
                {**subflow_payload, "output": last_output},
            )
            return last_output
        if node_type in (FlowNodeType.AGENT, FlowNodeType.CODE):
            agent_slug = getattr(node, "agent_slug", None)
            if not agent_slug and node_type == FlowNodeType.AGENT:
                last_output = {"status": "skipped", "reason": "no agent_slug"}
                continue
            try:
                from agentportcore.engine.application.use_cases.dag_exec import execute_dag_node

                last_output = await execute_dag_node(
                    agent_slug=agent_slug,
                    node_id=f"{subflow_run_id}_{node.node_id}",
                    task_description=getattr(node, "label", ""),
                    dag_thread_id=subflow_run_id,
                    run_id=subflow_run_id,
                    parent_output=last_output if isinstance(last_output, dict) else {"input": last_output},
                    input_vars={},
                    context={},
                    execution_mode="sequential",
                )
            except Exception as exc:
                last_output = {"status": "failed", "error": str(exc)}
        elif node_type == FlowNodeType.SUBFLOW:
            nested_subflow_id = getattr(node, "subflow_id", None) or getattr(node, "metadata", {}).get("subflow_id")
            if not nested_subflow_id:
                last_output = {"status": "skipped", "reason": "no subflow_id"}
                continue
            nested_node = SubflowNode(
                node_id=getattr(node, "node_id", "nested_subflow"),
                agent_slug=getattr(node, "agent_slug", None) or "subflow",
                depends_on=[],
                subflow_id=nested_subflow_id,
            )
            try:
                nested_result = await execute_subflow(
                    node=nested_node,
                    plan_outputs={},
                    blackboard=last_output if isinstance(last_output, dict) else {"input": last_output},
                    visited_subflows=visited,
                    parent_depth=current_depth,
                    parent_run_id=subflow_run_id,
                )
                last_output = nested_result
            except (SubflowDepthExceededError, SubflowCycleError):
                raise
            except Exception as exc:
                last_output = {"status": "failed", "error": str(exc)}
        else:
            last_output = {"status": "skipped", "node_type": str(node_type)}

    return last_output