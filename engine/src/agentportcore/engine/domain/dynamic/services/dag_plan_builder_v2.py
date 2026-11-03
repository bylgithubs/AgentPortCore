"""Phase 6 + Phase 11: DagPlanBuilderV2 — LLM 驱动 DAG 拓扑生成 + Wave 分批.

DAG 拓扑分层: 独立节点自动归入同一 wave, 依赖节点按拓扑序排列.

⚠️ 迁移说明 (2026-11):
  DagPlanBuilderV2 + PlannerAgent 是 Phase 11 DAG 流水线架构.
  已被 swarm_v20 (LangGraph Command.PARENT + Send 并行) 取代作为主架构.
  swarm_v20 通过 route_node → Send(sub_agents) 自动实现并行/串行调度,
  不再需要显式的 DAG 拓扑规划.

  本模块保留用于:
  1. DagPlan 手动执行场景 (用户显式指定 DAG 拓扑)
  2. PlannerAgent + SupervisorLoop 内部使用
  3. 渐进迁移期间双轨并行 (swarm_v20_mode=shadow)

  新功能开发请优先使用 swarm_v20 架构.
"""
from __future__ import annotations

import json as _json
import logging
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode, get_default_config
from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.agent import AgentManifest


NODE_DESC_ENRICH_PROMPT = """You are a DAG planner. Rewrite each node's description as a precise, actionable task.

User query: {user_query}

Current DAG nodes (id → current description):
{nodes_raw}

For each node, respond ONLY with valid JSON:
{{"node_id": "n1", "task_description": "具体可执行的任务描述, 含输入/产出预期"}}

Rules:
- task_description MUST be specific about what the agent should produce
- Consider the node's dependencies (inputs come from which previous nodes)
- Keep it under 80 characters
- Respond as a JSON array for all nodes
"""


NODE_ASSIGN_PROMPT = """You are a multi-agent task allocator.
For each node in the DAG plan, assign the best agent_slug and optional instance_id.

User query: {user_query}

DAG Plan nodes:
{nodes_raw}

Available Agents (with best instances):
{agents_raw}

Respond ONLY with a JSON array:
[
  {{"node_id": "n1", "agent_slug": "...", "instance_id": "...|null", "reason": "<5 words>"}},
  ...
]

Rules:
- agent_slug MUST be one from Available Agents list
- instance_id is optional (use null if no specific instance preferred)
- Ensure every node_id is covered exactly once
- Consider capability fit over name match
"""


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


    async def build_native_plan(
        self,
        user_query: str,
        *,
        complexity_level: str = "L2",
        conversation_history: list[dict[str, str]] | None = None,
        available_agents: list[str] | None = None,
    ) -> DagPlan | None:
        """Phase 6: PlannerAgent 原生规划 (LangGraph 骨架)."""
        try:
            from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
            agent = PlannerAgent()
            result = await agent.plan(
                query=user_query,
                complexity_level=complexity_level,
                conversation_history=conversation_history,
                available_agents=available_agents,
            )
            if result is None:
                return None
            if isinstance(result, DagPlan):
                if result.planner_source is None:
                    result.planner_source = "native_llm"
                    result.build_strategy = "native_llm_planner"
                return result
            try:
                from agentportcore.engine.domain.value_objects.planner import PlannerOutput
                if isinstance(result, PlannerOutput):
                    nodes = result.to_dag_nodes()
                    waves = result.compute_waves()
                    plan = DagPlan(
                        nodes=nodes,
                        waves=waves,
                        plan_type=result.plan_type or "dag",
                        complexity_level=complexity_level,
                        estimated_total_waves=len(waves),
                        planner_source="native_llm",
                        planner_reasoning=result.reasoning,
                        build_strategy="native_llm_planner",
                    )
                    return plan
            except Exception:
                pass
            return None
        except Exception as exc:
            self._logger.warning("build_native_plan failed: %s", exc)
            return None

    def build_with_modes(
        self,
        input_data: Any,
        manifest_map: dict[str, AgentManifest] | None = None,
    ) -> DagPlan:
        """同步构建入口 (兼容旧调用方).

        Phase 6 路由逻辑委托给 build_with_modes_async,
        此处仅做 loop.run_until_complete 包装.
        """
        import asyncio
        try:
            return asyncio.get_event_loop().run_until_complete(
                self.build_with_modes_async(input_data, manifest_map)
            )
        except Exception as _sync_exc:
            self._logger.debug("build_with_modes sync wrap failed, legacy fallback: %s", _sync_exc)
            plan = self._legacy.build(input_data)
            if manifest_map:
                self._mode_assigner.assign(plan.nodes, manifest_map)
            self._auto_wire_io_mappings(plan)
            return plan

    async def build_with_modes_async(
        self,
        input_data: Any,
        manifest_map: dict[str, AgentManifest] | None = None,
    ) -> DagPlan:
        """异步构建入口 (Phase 6 Native Planner 优先)."""
        try:
            from agentportcore.engine.config.settings import get_settings as _gs
            _s = _gs()
            if _s.enable_llm_native_planner:
                _q = str(input_data)[:200] if input_data else ""
                _np = await self.build_native_plan(_q)
                if _np is not None:
                    self._auto_wire_io_mappings(_np)
                    return _np
        except Exception as _exc:
            self._logger.debug("Phase 6 native planner skipped: %s", _exc)

        plan = self._legacy.build(input_data)

        if manifest_map:
            self._mode_assigner.assign(plan.nodes, manifest_map)

        self._auto_wire_io_mappings(plan)

        return plan

    async def build_with_plan_memory(
        self,
        input_data: Any,
        manifest_map: dict[str, AgentManifest] | None = None,
        *,
        user_query: str = "",
        min_similarity: float | None = None,
    ) -> DagPlan:
        """Phase 5: 带 PlanMemory 历史学习的构建入口.

        1. 先检索 PlanMemory.find_similar(user_query)
        2. 若有相似度 >= min_similarity 的历史 Plan → 做 refinement
        3. 否则 → fallback build_with_modes (或直接返回 DagPlan 输入)

        input_data 可以是 BuildPlanInput 也可以是已构建的 DagPlan.
        min_similarity 默认从 settings.plan_memory_retrieval_threshold 读取.
        """
        if min_similarity is None:
            try:
                from agentportcore.engine.config.settings import get_settings
                min_similarity = get_settings().plan_memory_retrieval_threshold
            except Exception:
                min_similarity = 0.3
        plan_mem = None
        try:
            from agentportcore.engine.domain.dynamic.services.plan_memory import get_plan_memory
            plan_mem = get_plan_memory()
        except Exception:
            pass

        baseline_plan = None
        if plan_mem is not None and user_query:
            try:
                similar_entries = await plan_mem.find_similar(
                    user_query, top_k=1, min_similarity=min_similarity,
                )
                if similar_entries:
                    entry = similar_entries[0]
                    baseline_plan = self._plan_from_json(entry.dag_plan_json)
                    self._logger.info(
                        f"[PlanMemory] hit: query similarity "
                        f"(entry={entry.user_query[:50]})"
                    )
            except Exception as exc:
                self._logger.debug(f"[PlanMemory] retrieval failed: {exc}")

        if baseline_plan is not None:
            _adapt = True
            try:
                from agentportcore.engine.config.settings import get_settings as _gs2
                _adapt = _gs2().plan_memory_adaptation_enabled
            except Exception:
                pass
            if _adapt:
                plan = await self._refine_from_baseline(baseline_plan, input_data, user_query)
            else:
                plan = baseline_plan
        elif isinstance(input_data, DagPlan):
            plan = input_data
            self._auto_wire_io_mappings(plan)
        else:
            plan = self.build_with_modes(input_data, manifest_map)

        return plan

    @staticmethod
    def _plan_from_json(plan_json: str) -> DagPlan | None:
        try:
            data = _json.loads(plan_json) if isinstance(plan_json, str) else plan_json
            nodes_raw = data.get("nodes", [])
            nodes: list[DagNode] = []
            for i, nr in enumerate(nodes_raw):
                deps = nr.get("depends_on", []) if isinstance(nr, dict) else []
                nodes.append(DagNode(
                    node_id=nr.get("node_id", f"n{i}") if isinstance(nr, dict) else f"n{i}",
                    agent_slug=nr.get("agent_slug", "") if isinstance(nr, dict) else "",
                    description=nr.get("description", "") if isinstance(nr, dict) else "",
                    depends_on=deps,
                ))
            waves_raw = data.get("waves") if isinstance(data, dict) else None
            if waves_raw:
                waves = waves_raw
            else:
                from agentportcore.engine.application.use_cases.dag_plan import topological_sort
                waves = topological_sort(nodes)
            return DagPlan(nodes=nodes, waves=waves)
        except Exception:
            return None

    async def _refine_from_baseline(
        self,
        baseline: DagPlan,
        input_data: Any,
        user_query: str,
    ) -> DagPlan:
        """基于历史 Plan 做轻量 refinement:
        - 保留拓扑结构 (waves)
        - 根据 input_data 调整 agent_slug
        - 自动 wire io mappings
        """
        plan = DagPlan(
            nodes=[DagNode(
                node_id=n.node_id,
                agent_slug=n.agent_slug,
                description=n.description,
                depends_on=list(n.depends_on),
                execution_mode=n.execution_mode,
            ) for n in baseline.nodes],
            waves=list(baseline.waves),
            verify_node=baseline.verify_node,
        )
        self._auto_wire_io_mappings(plan)
        self._logger.info(f"[PlanMemory] refined from baseline: {len(plan.nodes)} nodes")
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

    async def _enrich_node_descriptions_llm(
        self,
        plan: DagPlan,
        user_query: str,
    ) -> None:
        """用 LLM 把节点简单 description 重写成精准 task_description."""
        from agentportcore.engine.application.deps import llm_gateway

        nodes_raw = "\n".join(
            f'  {n.node_id}: "{n.description}" (depends_on={n.depends_on})' for n in plan.nodes
        )
        prompt = NODE_DESC_ENRICH_PROMPT.format(
            user_query=user_query[:600],
            nodes_raw=nodes_raw,
        )
        try:
            text = await llm_gateway.invoke_text(prompt, temperature=0.2)
            json_str = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            parsed = _json.loads(json_str)
            updates = {item["node_id"]: item.get("task_description", "") for item in parsed}
            for node in plan.nodes:
                if updates.get(node.node_id):
                    node.task_description = updates[node.node_id][:300]
                    node.assigned_by = (node.assigned_by + "+llm_desc") if node.assigned_by else "llm_desc"
            logger.debug(f"[Layer C] node descriptions enriched for {len(updates)}/{len(plan.nodes)} nodes")
        except Exception as exc:
            logger.warning(f"[Layer C] node description enrichment failed: {exc}, keeping originals")

    async def _assign_nodes_with_llm(
        self,
        plan: DagPlan,
        user_query: str,
        instance_candidates: dict[str, Any] | None,
    ) -> None:
        """Layer C: LLM 逐节点分配 agent_slug + config_instance_id."""
        import time as _time
        _t0 = _time.perf_counter()
        from agentportcore.engine.application.deps import llm_gateway

        if instance_candidates:
            agent_list = []
            for slug, cand in instance_candidates.items():
                if isinstance(cand, dict):
                    agent_list.append(
                        f"  {slug} (instance={cand.get('instance_id')}, "
                        f"score={cand.get('instance_score', 0):.2f}, "
                        f"scope={cand.get('share_scope', '?')})"
                    )
                else:
                    agent_list.append(f"  {slug}")
            agents_raw = "\n".join(agent_list)
        else:
            all_slugs = sorted({n.agent_slug for n in plan.nodes})
            agents_raw = "\n".join(f"  {s}" for s in all_slugs)

        nodes_raw = "\n".join(
            f'  {n.node_id}: agent="{n.agent_slug}", desc="{n.description[:60]}", depends_on={n.depends_on}'
            for n in plan.nodes
        )
        prompt = NODE_ASSIGN_PROMPT.format(
            user_query=user_query[:600],
            nodes_raw=nodes_raw,
            agents_raw=agents_raw,
        )
        try:
            text = await llm_gateway.invoke_text(prompt, temperature=0.1)
            json_str = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            parsed = _json.loads(json_str)

            valid_slugs = (
                set(instance_candidates.keys())
                if instance_candidates
                else {n.agent_slug for n in plan.nodes}
            )

            for item in parsed:
                nid = item.get("node_id")
                if not nid:
                    continue
                node = plan.node_map.get(nid)
                if node is None:
                    continue

                new_slug = item.get("agent_slug")
                if new_slug and new_slug in valid_slugs and new_slug != node.agent_slug:
                    logger.debug(
                        f"[Layer C] {nid}: {node.agent_slug} → {new_slug} "
                        f"(reason={item.get('reason', '?')})"
                    )
                    node.agent_slug = new_slug

                new_inst = item.get("instance_id")
                if new_inst and isinstance(new_inst, str):
                    node.config_instance_id = new_inst
                elif instance_candidates and isinstance(instance_candidates.get(node.agent_slug), dict):
                    cand = instance_candidates[node.agent_slug]
                    default_inst = cand.get("instance_id")
                    if default_inst:
                        node.config_instance_id = default_inst

                node.assigned_by = (node.assigned_by + "+llm_assign") if node.assigned_by else "llm_assign"

        except Exception as exc:
            logger.warning(f"[Layer C] LLM node assignment failed: {exc}, using plan defaults")
        finally:
            try:
                from agentportcore.engine.infrastructure import metrics
                _latency_ms = int((_time.perf_counter() - _t0) * 1000)
                metrics.observe(
                    "agentportcore_dag_node_assignment_latency_ms",
                    _latency_ms,
                    labels={"node_count": str(len(plan.nodes))},
                )
            except Exception:
                pass

    async def enrich_plan_with_llm(
        self,
        plan: DagPlan,
        user_query: str,
        *,
        complexity_level: str = "L2",
        complexity_source: str = "heuristic",
        complexity_confidence: float = 0.5,
        instance_candidates: dict[str, Any] | None = None,
        enable_node_desc: bool = False,
        enable_node_assign: bool = False,
    ) -> DagPlan:
        """Layer C 主入口：在基础 plan 上做 LLM 增强."""
        if not enable_node_desc and not enable_node_assign:
            return plan

        if enable_node_desc:
            await self._enrich_node_descriptions_llm(plan, user_query)

        if enable_node_assign and complexity_level in ("L3", "L4"):
            await self._assign_nodes_with_llm(plan, user_query, instance_candidates)
        else:
            self._logger.info(
                f"[Layer C] node assignment skipped: complexity={complexity_level}, "
                f"enable={enable_node_assign}"
            )

        return plan