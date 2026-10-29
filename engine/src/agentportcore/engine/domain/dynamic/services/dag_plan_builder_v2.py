from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode, get_default_config

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.agent import AgentManifest


class ExecutionModeAssigner:
    """根据 AgentManifest 能力和 DAG 拓扑，为每个 DagNode 推荐最优 ExecutionMode."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(__name__)

    def assign(
        self,
        nodes: list[DagNode],
        manifest_map: dict[str, AgentManifest],
    ) -> None:
        for node in nodes:
            manifest = manifest_map.get(node.agent_slug)
            if manifest is None:
                continue

            supported = set(manifest.supported_execution_modes)
            if not supported:
                supported = {ExecutionMode.COLLABORATIVE}

            if (
                manifest.is_subagent_capable
                and ExecutionMode.ISOLATED in supported
                and len(node.depends_on) > 0
            ):
                node.execution_mode = ExecutionMode.ISOLATED
            elif ExecutionMode.COLLABORATIVE in supported:
                node.execution_mode = ExecutionMode.COLLABORATIVE
            elif ExecutionMode.ISOLATED in supported:
                node.execution_mode = ExecutionMode.ISOLATED
            elif supported:
                node.execution_mode = next(iter(supported))
            else:
                node.execution_mode = ExecutionMode.COLLABORATIVE

            node.execution_mode_config = get_default_config(node.execution_mode)


class DagPlanBuilderV2:
    """融合 ExecutionMode 自动推荐 + input_mapping/output_key 的增强 DAG 构建器."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        from agentportcore.engine.domain.dynamic.services.dag_plan_builder import DagPlanBuilder
        self._legacy = DagPlanBuilder()
        self._mode_assigner = ExecutionModeAssigner(logger)
        self._logger = logger or logging.getLogger(__name__)

    def build_with_modes(
        self,
        input_data: Any,
        manifest_map: dict[str, AgentManifest] | None = None,
    ) -> DagPlan:
        plan = self._legacy.build(input_data)

        if manifest_map:
            self._mode_assigner.assign(plan.nodes, manifest_map)

        self._auto_wire_io_mappings(plan)

        return plan

    def build_group_chat(
        self,
        *,
        participants: list[str],
        rounds: int = 3,
        primary_agent: str | None = None,
        orchestrator: str = "rule",
    ) -> DagPlan:
        """构建 GroupChat 专用 DagPlan (plan_type='group_chat').

        Args:
            participants: 参与骨架 slug 列表 (round-robin speaker 顺序)
            rounds: 最大轮次数
            primary_agent: 主骨架 (可选, 用于元数据标记)
            orchestrator: 编排模式 'rule' (轮次) | 'llm' (LLM 选 speaker)
        """
        self._logger.info(
            f"building group_chat plan: participants={participants}, rounds={rounds}, orchestrator={orchestrator}"
        )
        return DagPlan(
            plan_type="group_chat",
            
            group_chat_participants=list(participants),
            group_chat_rounds=rounds,
            group_chat_orchestrator=orchestrator,
        )

    def _auto_wire_io_mappings(self, plan: DagPlan) -> None:
        node_map = plan.node_map
        for node in plan.nodes:
            if node.output_key is None:
                node.output_key = f"{node.node_id}_result"

            if not node.input_mapping and node.depends_on:
                mapping: dict[str, str] = {}
                for dep_id in node.depends_on:
                    dep_node = node_map.get(dep_id)
                    if dep_node and dep_node.output_key:
                        mapping[dep_node.output_key] = dep_node.output_key
                node.input_mapping = mapping