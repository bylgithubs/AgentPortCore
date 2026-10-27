from __future__ import annotations

import json
import logging
import uuid
from enum import StrEnum
from typing import Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan, DagSession


class ReplanningStrategy(StrEnum):
    S1_RETRY_SAME = "s1_retry_same_agent"
    S2_SWITCH_AGENT = "s2_switch_agent"
    S3_SKIP_NODE = "s3_skip_node_verify"
    S4_REWRITE_SUBGRAPH = "s4_rewrite_subgraph"


_REASON_TIMEOUT_KEYWORDS = {"timeout", "rate_limit", "temporarily", "busy", "overloaded", "503", "429", "connect"}
_REASON_CAPABILITY_KEYWORDS = {"cannot", "unable", "not_supported", "capability", "refuse", "i cannot", "i can't"}
_REASON_SKIP_KEYWORDS = {"skip", "optional", "non-critical", "best-effort"}
_REASON_TOPOLOGY_KEYWORDS = {"graph", "topology", "cycle", "invalid_plan", "subgraph"}


class Replanner:
    """融合 AAP SubagentRunService + PortCore 原生 DAG 的真逻辑 Replanner.

    四种策略 (融合方案第五章):
      S1 Retry Same Agent   — Agent 临时性故障，同 agent_slug 换 thread_id 重试
      S2 Switch Agent       — Agent 能力不匹配，从候选池找同能力备选
      S3 Skip Node + Verify — Node 非必选，标记 skipped 后推进后续节点
      S4 Rewrite Subgraph   — 多节点失败或拓扑损坏，局部重构

    与 Port 组交互 (融合方案 6.2):
      S1 → PlanningPort.replace_step(node_id, new_node)
      S2 → SemanticPort.match_agents + PlanningPort.replace_step
      S3 → PlanningPort.mark_step(node_id, "skipped") + recompute_waves
      S4 → PlanningPort.build_graph(intent, available_agents) + replace_subgraph
    """

    def __init__(
        self,
        max_replans: int = 3,
        logger: logging.Logger | None = None,
        semantic_port: Any | None = None,
        dag_plan_builder: Any | None = None,
        available_agents_provider: Any | None = None,
    ) -> None:
        self._max_replans = max_replans
        self._attempts: dict[str, int] = {}
        self._last_strategy: dict[str, ReplanningStrategy] = {}
        self._logger = logger or logging.getLogger(__name__)
        self._semantic_port = semantic_port
        self._builder = dag_plan_builder
        self._available_agents_provider = available_agents_provider

    # ── 策略选择 ────────────────────────────────────────────────────

    def select_strategy(
        self,
        dag_session: DagSession,
        failed_node_id: str,
        reason: str,
    ) -> ReplanningStrategy:
        node = dag_session.dag_plan.node_map.get(failed_node_id)
        reason_lower = (reason or "").lower()

        if dag_session.replan_round >= self._max_replans:
            self._logger.warning(
                "Replanner: max replans (%d) reached for session=%s — forcing S3 skip",
                self._max_replans, dag_session.dag_thread_id,
            )
            return ReplanningStrategy.S3_SKIP_NODE

        current_attempt = self._attempts.get(dag_session.dag_thread_id, 0)
        node_is_optional = False
        if node is not None and dag_session.dag_plan.verify_node is not None:
            verify_deps = dag_session.dag_plan.verify_node.depends_on
            node_is_optional = failed_node_id not in verify_deps

        has_timeout = any(kw in reason_lower for kw in _REASON_TIMEOUT_KEYWORDS)
        has_capability = any(kw in reason_lower for kw in _REASON_CAPABILITY_KEYWORDS)
        has_skip_hint = any(kw in reason_lower for kw in _REASON_SKIP_KEYWORDS)
        has_topology = any(kw in reason_lower for kw in _REASON_TOPOLOGY_KEYWORDS)

        if has_topology or current_attempt >= 2:
            strategy = ReplanningStrategy.S4_REWRITE_SUBGRAPH
        elif has_capability and node is not None and node_is_optional:
            strategy = ReplanningStrategy.S2_SWITCH_AGENT
        elif has_skip_hint or node_is_optional:
            strategy = ReplanningStrategy.S3_SKIP_NODE
        elif has_timeout:
            strategy = ReplanningStrategy.S1_RETRY_SAME
        elif has_capability:
            strategy = ReplanningStrategy.S2_SWITCH_AGENT
        elif current_attempt == 0:
            strategy = ReplanningStrategy.S1_RETRY_SAME
        else:
            strategy = ReplanningStrategy.S3_SKIP_NODE if node_is_optional else ReplanningStrategy.S2_SWITCH_AGENT

        self._logger.info(
            "Replanner: select_strategy=%s session=%s failed=%s reason=%s attempt=%d",
            strategy.value, dag_session.dag_thread_id, failed_node_id, reason[:80], current_attempt + 1,
        )
        self._last_strategy[dag_session.dag_thread_id] = strategy
        return strategy

    # ── 统一入口 ────────────────────────────────────────────────────

    async def replan_on_failure(
        self,
        dag_session: DagSession,
        failed_node_id: str,
        reason: str,
    ) -> DagPlan | None:
        attempt = self._attempts.get(dag_session.dag_thread_id, 0)
        if attempt >= self._max_replans:
            self._logger.warning(
                "Replanner: max replans (%d) reached for session=%s",
                self._max_replans, dag_session.dag_thread_id,
            )
            return None

        self._attempts[dag_session.dag_thread_id] = attempt + 1
        dag_session.replan_round = attempt + 1

        strategy = self.select_strategy(dag_session, failed_node_id, reason)

        if strategy == ReplanningStrategy.S1_RETRY_SAME:
            return self.execute_retry_same_agent(dag_session, failed_node_id)
        elif strategy == ReplanningStrategy.S2_SWITCH_AGENT:
            return await self.execute_switch_agent(dag_session, failed_node_id, reason)
        elif strategy == ReplanningStrategy.S3_SKIP_NODE:
            return self.execute_skip_node(dag_session, failed_node_id)
        elif strategy == ReplanningStrategy.S4_REWRITE_SUBGRAPH:
            return await self.execute_rewrite_subgraph(dag_session, failed_node_id, reason)

        return None

    # ── S1: Retry Same Agent ────────────────────────────────────────

    def execute_retry_same_agent(
        self,
        dag_session: DagSession,
        failed_node_id: str,
    ) -> DagPlan | None:
        node = dag_session.dag_plan.node_map.get(failed_node_id)
        if node is None:
            return None

        new_id = f"{node.node_id}_retry_{self._attempts.get(dag_session.dag_thread_id, 1)}"
        new_node = DagNode(
            node_id=new_id,
            agent_slug=node.agent_slug,
            description=node.description,
            depends_on=list(node.depends_on),
            config_instance_id=node.config_instance_id,
            execution_mode=node.execution_mode,
            execution_mode_config=node.execution_mode_config,
            input_mapping=dict(node.input_mapping),
            output_key=node.output_key,
            verify_by=node.verify_by,
            condition_expr=node.condition_expr,
            status="pending",
            thread_id=None,
        )

        new_nodes: list[DagNode] = []
        for n in dag_session.dag_plan.nodes:
            if n.node_id == failed_node_id:
                new_nodes.append(new_node)
            else:
                n.depends_on = [new_id if d == failed_node_id else d for d in n.depends_on]
                new_nodes.append(n)

        waves = self._compute_waves(new_nodes)
        new_plan = DagPlan(
            nodes=new_nodes,
            waves=waves,
            verify_node=dag_session.dag_plan.verify_node,
            plan_type=dag_session.dag_plan.plan_type,
            complexity_level=dag_session.dag_plan.complexity_level,
            estimated_total_waves=len(waves),
        )
        dag_session.dag_plan = new_plan
        dag_session.status = "dag_running"
        self._logger.info("Replanner S1: retry same agent new_node_id=%s", new_id)
        return new_plan

    # ── S2: Switch Agent ────────────────────────────────────────────

    async def execute_switch_agent(
        self,
        dag_session: DagSession,
        failed_node_id: str,
        reason: str,
    ) -> DagPlan | None:
        node = dag_session.dag_plan.node_map.get(failed_node_id)
        if node is None:
            return None

        new_slug: str | None = None
        fallback_candidates = self._get_fallback_candidates(dag_session, failed_node_id)

        if self._semantic_port is not None and self._available_agents_provider is not None:
            try:
                agents = self._available_agents_provider()
                subtask = {"role": node.agent_slug, "description": node.description}
                matched = await self._semantic_port.match_agents(subtask, agents)
                if matched:
                    for candidate in matched:
                        slug = candidate.get("slug") if isinstance(candidate, dict) else str(candidate)
                        if slug and slug != node.agent_slug:
                            new_slug = slug
                            break
            except Exception as exc:
                self._logger.warning("Replanner S2: semantic_port fallback failed: %s", exc)

        if new_slug is None:
            new_slug = fallback_candidates[0] if fallback_candidates else node.agent_slug
            self._logger.info("Replanner S2: using fallback candidate slug=%s", new_slug)

        new_id = f"{node.node_id}_switch_{self._attempts.get(dag_session.dag_thread_id, 1)}"
        new_node = DagNode(
            node_id=new_id,
            agent_slug=new_slug,
            description=node.description,
            depends_on=list(node.depends_on),
            config_instance_id=node.config_instance_id,
            execution_mode=node.execution_mode,
            execution_mode_config=node.execution_mode_config,
            input_mapping=dict(node.input_mapping),
            output_key=node.output_key,
            verify_by=node.verify_by,
            condition_expr=node.condition_expr,
            status="pending",
            thread_id=None,
        )

        new_nodes: list[DagNode] = []
        for n in dag_session.dag_plan.nodes:
            if n.node_id == failed_node_id:
                new_nodes.append(new_node)
            else:
                n.depends_on = [new_id if d == failed_node_id else d for d in n.depends_on]
                new_nodes.append(n)

        waves = self._compute_waves(new_nodes)
        new_plan = DagPlan(
            nodes=new_nodes,
            waves=waves,
            verify_node=dag_session.dag_plan.verify_node,
            plan_type=dag_session.dag_plan.plan_type,
            complexity_level=dag_session.dag_plan.complexity_level,
            estimated_total_waves=len(waves),
        )
        dag_session.dag_plan = new_plan
        dag_session.status = "dag_running"
        self._logger.info("Replanner S2: switch agent failed=%s new_slug=%s new_id=%s", failed_node_id, new_slug, new_id)
        return new_plan

    def _get_fallback_candidates(
        self,
        dag_session: DagSession,
        failed_node_id: str,
    ) -> list[str]:
        existing_slugs = {n.agent_slug for n in dag_session.dag_plan.nodes}
        fallback_pool = ["researcher_agent", "analyst_agent", "writer_agent", "coder_agent", "reviewer_agent", "primary"]
        return [s for s in fallback_pool if s not in existing_slugs]

    # ── S3: Skip Node + Verify ──────────────────────────────────────

    def execute_skip_node(
        self,
        dag_session: DagSession,
        failed_node_id: str,
    ) -> DagPlan | None:
        node_map = dag_session.dag_plan.node_map
        if failed_node_id not in node_map:
            return None

        new_nodes: list[DagNode] = []
        for n in dag_session.dag_plan.nodes:
            if n.node_id == failed_node_id:
                self._logger.info("Replanner S3: skipping node_id=%s", failed_node_id)
                continue
            n.depends_on = [d for d in n.depends_on if d != failed_node_id]
            new_nodes.append(n)

        if not new_nodes:
            self._logger.warning("Replanner S3: all nodes skipped — aborting")
            dag_session.status = "dag_failed"
            return None

        waves = self._compute_waves(new_nodes)
        new_verify = None
        orig_verify = dag_session.dag_plan.verify_node
        if orig_verify is not None and orig_verify.node_id != failed_node_id:
            new_verify = orig_verify

        new_plan = DagPlan(
            nodes=new_nodes,
            waves=waves,
            verify_node=new_verify,
            plan_type=dag_session.dag_plan.plan_type,
            complexity_level=dag_session.dag_plan.complexity_level,
            estimated_total_waves=len(waves),
        )
        dag_session.dag_plan = new_plan
        dag_session.status = "dag_running"
        self._logger.info("Replanner S3: skipped, remaining_nodes=%d waves=%d", len(new_nodes), len(waves))
        return new_plan

    # ── S4: Rewrite Subgraph ───────────────────────────────────────

    async def execute_rewrite_subgraph(
        self,
        dag_session: DagSession,
        failed_node_id: str,
        reason: str,
    ) -> DagPlan | None:
        node_map = dag_session.dag_plan.node_map
        failed_node = node_map.get(failed_node_id)
        if failed_node is None:
            return None

        surviving_nodes: list[DagNode] = []
        for n in dag_session.dag_plan.nodes:
            if n.node_id != failed_node_id:
                surviving_nodes.append(n)

        failed_descendants = self._collect_descendants(dag_session.dag_plan.nodes, failed_node_id)
        surviving_ids = {n.node_id for n in surviving_nodes}
        kept_nodes: list[DagNode] = []
        for n in surviving_nodes:
            if n.node_id in failed_descendants and failed_descendants.issubset(surviving_ids):
                n.depends_on = [d for d in n.depends_on if d in surviving_ids]
                kept_nodes.append(n)
            elif n.node_id not in failed_descendants:
                n.depends_on = [d for d in n.depends_on if d in surviving_ids]
                kept_nodes.append(n)

        if not kept_nodes:
            self._logger.warning("Replanner S4: no surviving nodes after filtering — S3 fallback")
            return self.execute_skip_node(dag_session, failed_node_id)

        new_subgraph_nodes: list[DagNode] = []
        intent_summary = f"Rewrite after failure: {failed_node.description or failed_node_id}"

        llm_describe = await self._call_llm_for_rewrite(failed_node, dag_session)
        llm_input: dict | None = None
        if llm_describe:
            try:
                parsed = json.loads(llm_describe)
                llm_input = {
                    "query": parsed.get("query", intent_summary),
                    "primary_agent": parsed.get("primary_agent", failed_node.agent_slug),
                    "sub_agents": parsed.get("sub_agents", []),
                }
                self._logger.info("Replanner S4: LLM describe parsed OK")
            except (json.JSONDecodeError, AttributeError):
                self._logger.warning("Replanner S4: LLM describe not valid JSON, using raw as query")
                llm_input = {"query": llm_describe, "primary_agent": failed_node.agent_slug, "sub_agents": []}

        if self._builder is not None:
            try:
                from agentportcore.engine.domain.dynamic.services.dag_plan_builder import BuildPlanInput

                li = llm_input or {}
                primary_agent = li.get("primary_agent") or failed_node.agent_slug
                existing_slugs = {n.agent_slug for n in kept_nodes}
                fallback_pool = ["researcher_agent", "analyst_agent", "writer_agent"]
                llm_sub = li.get("sub_agents", []) or []
                sub_agents = [s for s in llm_sub + fallback_pool if s not in existing_slugs][:2]

                rebuilt = self._builder.build(
                    BuildPlanInput(
                        query=li.get("query") or intent_summary,
                        primary_agent=primary_agent,
                        sub_agents=sub_agents,
                        complexity_level=dag_session.dag_plan.complexity_level,
                        custom_nodes=[],
                    )
                )
                idx = 0
                for n in rebuilt.nodes:
                    new_id = f"rewrite_{uuid.uuid4().hex[:8]}_{idx}"
                    n.node_id = new_id
                    n.depends_on = list(n.depends_on)
                    new_subgraph_nodes.append(n)
                    idx += 1
            except Exception as exc:
                self._logger.warning("Replanner S4: builder failed: %s — falling back to simple retry", exc)

        if not new_subgraph_nodes:
            new_subgraph_nodes = self._build_simple_chain(failed_node, failed_node_id, dag_session.replan_round)

        all_nodes = kept_nodes + new_subgraph_nodes
        waves = self._compute_waves(all_nodes)

        new_verify = dag_session.dag_plan.verify_node
        if new_verify is not None and new_verify.node_id == failed_node_id:
            new_verify = None

        new_plan = DagPlan(
            nodes=all_nodes,
            waves=waves,
            verify_node=new_verify,
            plan_type=dag_session.dag_plan.plan_type,
            complexity_level=dag_session.dag_plan.complexity_level,
            estimated_total_waves=len(waves),
        )
        dag_session.dag_plan = new_plan
        dag_session.status = "dag_running"
        self._logger.info(
            "Replanner S4: rewrite_subgraph kept=%d new_subgraph=%d waves=%d",
            len(kept_nodes), len(new_subgraph_nodes), len(waves),
        )
        return new_plan


    async def _call_llm_for_rewrite(
        self,
        failed_node: DagNode,
        dag_session: DagSession,
    ) -> str | None:
        '''调用真实 LLM 根据失败节点 generate 新 DagPlan describe.

        通过 agent_registry.get("planner_agent") 获取 LLM planner,
        如果 agent_registry 不可用则返回 None, S4 自动 fallback 到 dag_plan_builder.
        '''
        try:
            from agentportcore.engine.infrastructure.container import agent_registry
            planner = agent_registry.get("planner_agent") or agent_registry.get("replan_agent")
            if planner is None:
                return None
        except Exception:
            return None

        prompt_lines = [
            "You are a DAG replanner. The following node FAILED in execution:",
            f"  node_id: {failed_node.node_id}",
            f"  description: {failed_node.description}",
            f"  agent_slug: {failed_node.agent_slug}",
            f"  reason: {dag_session.last_error or 'unknown'}",
            "",
            "Generate a JSON describe for a replacement subgraph with this shape:",
            '{"query": str, "primary_agent": str, "sub_agents": [str]}',
            "Return ONLY the JSON.",
        ]
        prompt = "\n".join(prompt_lines)
        try:
            result = await planner.generate(prompt)
            if result:
                return result.strip()
        except Exception as exc:
            self._logger.warning("Replanner S4 LLM call failed: %s", exc)
        return None

    @staticmethod
    def _collect_descendants(nodes: list[DagNode], root_id: str) -> set[str]:
        node_map = {n.node_id: n for n in nodes}
        descendants: set[str] = {root_id}
        changed = True
        while changed:
            changed = False
            for n in nodes:
                if n.node_id not in descendants:
                    for dep in n.depends_on:
                        if dep in descendants:
                            descendants.add(n.node_id)
                            changed = True
                            break
        return descendants

    @staticmethod
    def _build_simple_chain(
        failed_node: DagNode,
        failed_id: str,
        replan_round: int,
    ) -> list[DagNode]:
        chain: list[DagNode] = []
        for i in range(2):
            chain.append(DagNode(
                node_id=f"rebuild_{replan_round}_{i}_{uuid.uuid4().hex[:6]}",
                agent_slug=failed_node.agent_slug,
                description=f"Rebuild step {i + 1} after failure of {failed_id}",
                depends_on=[chain[-1].node_id] if chain else [],
                execution_mode=failed_node.execution_mode,
            ))
        return chain

    @staticmethod
    def _compute_waves(nodes: list[DagNode]) -> list[list[str]]:
        node_map = {n.node_id: n for n in nodes}
        in_degree: dict[str, int] = dict.fromkeys(node_map, 0)
        adjacency: dict[str, list[str]] = {n_id: [] for n_id in node_map}
        for node in nodes:
            for dep_id in node.depends_on:
                if dep_id in node_map:
                    adjacency[dep_id].append(node.node_id)
                    in_degree[node.node_id] += 1
        waves: list[list[str]] = []
        remaining = dict(in_degree)
        while remaining:
            wave = sorted([n_id for n_id, deg in remaining.items() if deg == 0])
            if not wave:
                break
            waves.append(wave)
            for n_id in wave:
                del remaining[n_id]
                for neighbor in adjacency.get(n_id, []):
                    if neighbor in remaining:
                        remaining[neighbor] -= 1
        return waves