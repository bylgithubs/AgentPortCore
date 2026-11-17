from __future__ import annotations

import json
import logging
import time
import uuid
from enum import StrEnum
from typing import Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan, DagSession
from loguru import logger

_LLM_STRATEGY_PROMPT = """You are a DAG replanner. A node failed.

node_id: {node_id}
agent_slug: {agent_slug}
description: {desc}
failure_reason: {reason}
attempt: {attempt}
complexity_level: {complexity}

Choose ONE strategy (reply ONLY the letter S1/S2/S3/S4):
  S1 = Retry same agent (transient error like timeout)
  S2 = Switch to a different agent (capability mismatch)
  S3 = Skip this node (optional, non-critical)
  S4 = Rewrite surrounding subgraph (structural/topology failure)

Decision:"""

_REWRITE_PROMPT = """You are a DAG subgraph replanner.
A node FAILED in this DAG and needs replacement.
{memory_block}
Original DAG (node_id → agent_slug, desc, deps):
{nodes_raw}

Failed node: id={failed_id}, agent={failed_agent}, desc="{failed_desc}"
Failure reason: {reason}
Complexity: {complexity}
Round: {round}

Available agents: {agents_raw}

Respond ONLY with valid JSON:
{{
  "new_nodes": [
    {{"node_id": "...", "agent_slug": "...", "description": "...", "depends_on": ["..."]}},
    ...
  ]
}}

Rules:
- Replace the failed node with 1-3 new nodes
- Keep ids of all pre-existing nodes unchanged
- Must produce valid topological ordering
- Keep it lightweight (total new nodes ≤ 3)"""


class ReplanningStrategy(StrEnum):
    S1_RETRY_SAME = "s1_retry_same_agent"
    S2_SWITCH_AGENT = "s2_switch_agent"
    S3_SKIP_NODE = "s3_skip_node_verify"
    S4_REWRITE_SUBGRAPH = "s4_rewrite_subgraph"
    S5_EXPAND = "s5_expand_expert_node"


_REASON_TIMEOUT_KEYWORDS = {"timeout", "rate_limit", "temporarily", "busy", "overloaded", "503", "429", "connect"}
_REASON_CAPABILITY_KEYWORDS = {"cannot", "unable", "not_supported", "capability", "refuse", "i cannot", "i can't"}
_REASON_SKIP_KEYWORDS = {"skip", "optional", "non-critical", "best-effort"}
_REASON_TOPOLOGY_KEYWORDS = {"graph", "topology", "cycle", "invalid_plan", "subgraph"}



def _best_desc(node) -> str:
    """优先 LLM 生成的 task_description, 回退骨架级 description."""
    td = getattr(node, "task_description", None)
    if td:
        return td
    return getattr(node, "description", "")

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
        self._last_strategy_used: str = "unknown"
        self._last_failed_node: str = ""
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
        complexity_level = getattr(dag_session.dag_plan, "complexity_level", "L2") or "L2"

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
        else:
            try:
                from agentportcore.engine.config.settings import get_settings as _rgs
                _rs = _rgs()
                if _rs.enable_dynamic_node_manager and _rs.replanner_expand_enabled and current_attempt == 0 and complexity_level in ("L3", "L4"):
                    strategy = ReplanningStrategy.S5_EXPAND
                elif current_attempt == 0:
                    strategy = ReplanningStrategy.S1_RETRY_SAME
                else:
                    strategy = ReplanningStrategy.S3_SKIP_NODE if node_is_optional else ReplanningStrategy.S2_SWITCH_AGENT
            except Exception:
                if current_attempt == 0:
                    strategy = ReplanningStrategy.S1_RETRY_SAME
                else:
                    strategy = ReplanningStrategy.S3_SKIP_NODE if node_is_optional else ReplanningStrategy.S2_SWITCH_AGENT

        self._logger.info(
            "Replanner heuristic: select_strategy=%s session=%s failed=%s reason=%s attempt=%d",
            strategy.value, dag_session.dag_thread_id, failed_node_id, reason[:80], current_attempt + 1,
        )
        self._last_strategy[dag_session.dag_thread_id] = strategy
        return strategy

    async def llm_select_strategy(
        self,
        dag_session: DagSession,
        failed_node_id: str,
        reason: str,
        heuristic_fallback: ReplanningStrategy | None = None,
    ) -> ReplanningStrategy:
        """Phase 3 LLM 辅助策略选择 — 双轨融合，LLM 胜出则覆盖启发式."""
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            if not settings.enable_llm_replan:
                return heuristic_fallback or self.select_strategy(dag_session, failed_node_id, reason)

            from agentportcore.engine.application.deps import llm_gateway
        except Exception:
            return heuristic_fallback or self.select_strategy(dag_session, failed_node_id, reason)

        node = dag_session.dag_plan.node_map.get(failed_node_id)
        complexity = getattr(dag_session.dag_plan, "complexity_level", "L2") or "L2"
        attempt = self._attempts.get(dag_session.dag_thread_id, 0)

        prompt = _LLM_STRATEGY_PROMPT.format(
            node_id=failed_node_id,
            agent_slug=node.agent_slug if node else "?",
            desc=(_best_desc(node) if node else "?")[:100],
            reason=(reason or "?")[:200],
            attempt=attempt + 1,
            complexity=complexity,
        )
        try:
            text = await llm_gateway.invoke_text(prompt, temperature=0.1)
            letter = text.strip().upper().lstrip("S").split()[0][:1] if text.strip() else ""
            mapping = {
                "1": ReplanningStrategy.S1_RETRY_SAME,
                "2": ReplanningStrategy.S2_SWITCH_AGENT,
                "3": ReplanningStrategy.S3_SKIP_NODE,
                "4": ReplanningStrategy.S4_REWRITE_SUBGRAPH,
            }
            llm_strategy = mapping.get(letter)
            if llm_strategy and heuristic_fallback is None:
                self._logger.info("Replanner LLM: picked %s (override heuristic)", llm_strategy.value)
                return llm_strategy
            return heuristic_fallback or self.select_strategy(dag_session, failed_node_id, reason)
        except Exception as exc:
            logger.warning(f"Replanner LLM strategy select failed: {exc}, using heuristic")
            return heuristic_fallback or self.select_strategy(dag_session, failed_node_id, reason)

    def _snapshot_before_replan(self, dag_session: DagSession, failed_node_id: str) -> None:
        checkpoint = {
            "round": dag_session.replan_round,
            "failed_node_id": failed_node_id,
            "timestamp": time.time(),
            "node_ids": [n.node_id for n in dag_session.dag_plan.nodes],
            "waves": [list(w) for w in dag_session.dag_plan.waves],
            "status": dag_session.status,
        }
        dag_session.replan_checkpoints.append(checkpoint)
        self._logger.info(
            "Replanner checkpoint saved: round=%d failed=%s nodes=%d waves=%d",
            dag_session.replan_round, failed_node_id,
            len(checkpoint["node_ids"]), len(checkpoint["waves"]),
        )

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

        self._snapshot_before_replan(dag_session, failed_node_id)

        strategy = self.select_strategy(dag_session, failed_node_id, reason)

        if strategy == ReplanningStrategy.S1_RETRY_SAME:
            return self.execute_retry_same_agent(dag_session, failed_node_id)
        elif strategy == ReplanningStrategy.S2_SWITCH_AGENT:
            return await self.execute_switch_agent(dag_session, failed_node_id, reason)
        elif strategy == ReplanningStrategy.S3_SKIP_NODE:
            return self.execute_skip_node(dag_session, failed_node_id)
        elif strategy == ReplanningStrategy.S4_REWRITE_SUBGRAPH:
            return await self.execute_rewrite_subgraph(dag_session, failed_node_id, reason)
        elif strategy == ReplanningStrategy.S5_EXPAND:
            return self.execute_expand_expert_node(dag_session, failed_node_id, reason)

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
            description=_best_desc(node),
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

        # Layer B: instance_candidates 优先作为备选 slug 池
        _layer_b_slugs: list[str] | None = None
        _ic = getattr(dag_session, "instance_candidates", None)
        if _ic and isinstance(_ic, dict):
            _layer_b_slugs = list(_ic.keys())

        available = None
        if self._available_agents_provider:
            try:
                available = [
                    a if isinstance(a, str)
                    else (a.get("slug") if isinstance(a, dict) else str(a))
                    for a in self._available_agents_provider()
                ]
            except Exception:
                pass
        if _layer_b_slugs:
            # 合并 Layer B 和全量，Layer B 优先
            _merged = list(dict.fromkeys(
                ([s for s in _layer_b_slugs if s != node.agent_slug]) +
                ([a for a in (available or []) if a != node.agent_slug])
            ))
            available = _merged

        new_slug: str | None = None
        fallback_candidates = self._get_fallback_candidates(dag_session, failed_node_id, available_candidates=available)

        # Phase 21 A: CapabilityAwareReplanner 结构化能力精确匹配 —— 优先于 semantic_port
        if new_slug is None:
            new_slug = self._try_capability_aware_match(node, available)

        if self._semantic_port is not None and self._available_agents_provider is not None and new_slug is None:
            try:
                agents = self._available_agents_provider()
                subtask = {"role": node.agent_slug, "description": _best_desc(node)}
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

        _new_instance_id = None
        _instance_cand = getattr(dag_session, "instance_candidates", None)
        if _instance_cand and isinstance(_instance_cand, dict):
            _cand = _instance_cand.get(new_slug)
            if _cand is not None:
                _new_instance_id = (
                    getattr(_cand, "instance_id", None)
                    if not isinstance(_cand, str)
                    else _cand
                )

        new_id = f"{node.node_id}_switch_{self._attempts.get(dag_session.dag_thread_id, 1)}"
        new_node = DagNode(
            node_id=new_id,
            agent_slug=new_slug,
            description=_best_desc(node),
            depends_on=list(node.depends_on),
            config_instance_id=_new_instance_id,
            execution_mode=node.execution_mode,
            execution_mode_config=node.execution_mode_config,
            input_mapping=dict(node.input_mapping),
            output_key=node.output_key,
            verify_by=node.verify_by,
            condition_expr=node.condition_expr,
            status="pending",
            thread_id=None,
            assigned_by="replanner_s2",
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
        self._logger.info(
            "Replanner S2: switch agent failed=%s new_slug=%s new_id=%s new_instance=%s",
            failed_node_id, new_slug, new_id, _new_instance_id,
        )
        return new_plan

    def _get_fallback_candidates(
        self,
        dag_session: DagSession,
        failed_node_id: str,
        available_candidates: list[str] | None = None,
    ) -> list[str]:
        existing_slugs = {n.agent_slug for n in dag_session.dag_plan.nodes}
        if available_candidates:
            return [s for s in available_candidates if s not in existing_slugs]
        if self._available_agents_provider is not None:
            try:
                agents = self._available_agents_provider()
                all_slugs = [
                    a if isinstance(a, str)
                    else (a.get("slug") if isinstance(a, dict) else str(a))
                    for a in agents
                ]
                return [s for s in all_slugs if s and s not in existing_slugs]
            except Exception:
                pass
        generic_pool = ["researcher_agent", "analyst_agent", "writer_agent", "coder_agent", "reviewer_agent"]
        return [s for s in generic_pool if s not in existing_slugs]

    def _try_capability_aware_match(self, node: Any, available_candidates: list[str] | None) -> str | None:
        """Phase 21 A: CapabilityAwareReplanner 结构化能力精确匹配 —— 优先 semantic_port."""
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            if settings is None or not getattr(settings, "enable_capability_aware_replanner", False):
                return None
        except Exception:
            return None

        required_cap = getattr(node, "required_capability", None) or getattr(node, "task_type", "") or getattr(node, "description", "")
        if not required_cap:
            return None

        try:
            from agentportcore.engine.domain.dynamic.services.capability_aware_replanner import (
                CapabilityAwareReplanner,
            )
            replanner = CapabilityAwareReplanner()
            results = replanner.find_candidates(
                required_cap,
                exclude_slugs={node.agent_slug} if node.agent_slug else None,
            )
            if results:
                slug = results[0].candidate_slug
                match_type = results[0].match_type
                self._logger.info(
                    "Replanner S2: CapabilityAwareReplanner matched slug=%s (type=%s, score=%.3f)",
                    slug, match_type, results[0].combined_score,
                )
                return slug
        except Exception as exc:
            self._logger.debug("CapabilityAwareReplanner match skipped: %s", exc)
        return None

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
            if (n.node_id in failed_descendants and failed_descendants.issubset(surviving_ids)) or n.node_id not in failed_descendants:
                n.depends_on = [d for d in n.depends_on if d in surviving_ids]
                kept_nodes.append(n)

        if not kept_nodes:
            self._logger.warning("Replanner S4: no surviving nodes after filtering — S3 fallback")
            return self.execute_skip_node(dag_session, failed_node_id)

        new_subgraph_nodes: list[DagNode] = []
        intent_summary = f"Rewrite after failure: {_best_desc(failed_node) or failed_node_id}"

        instance_cand = None
        if self._available_agents_provider:
            try:
                prov = self._available_agents_provider()
                if isinstance(prov, dict):
                    instance_cand = prov
            except Exception:
                pass
        llm_describe = await self._call_llm_for_rewrite(failed_node, dag_session, instance_candidates=instance_cand)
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
                from agentportcore.engine.domain.value_objects.planner import BuildPlanInput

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
                for idx, n in enumerate(rebuilt.nodes):
                    new_id = f"rewrite_{uuid.uuid4().hex[:8]}_{idx}"
                    n.node_id = new_id
                    n.depends_on = list(n.depends_on)
                    new_subgraph_nodes.append(n)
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



    def execute_expand_expert_node(
        self,
        dag_session: Any,
        failed_node_id: str,
        reason: str = "",
    ):
        """Phase 8 S5: 把一个失败节点拆成 2 个专家节点链."""
        try:
            from agentportcore.engine.domain.dynamic.services.dynamic_node_manager import DynamicNodeManager
            dnm = DynamicNodeManager(self._logger)
            plan = dag_session.dag_plan
            node = plan.node_map.get(failed_node_id)
            if node is None:
                return None

            plan.nodes = [n for n in plan.nodes if n.node_id != failed_node_id]
            prev = failed_node_id
            expert_slugs = self._try_agent_registry_slugs() or [node.agent_slug]
            for i in range(2):
                new_slug = expert_slugs[i % len(expert_slugs)]
                inserted = dnm.insert_after(
                    plan, prev, agent_slug=new_slug,
                    description=f"[S5 Expert {i+1}] split from {failed_node_id}",
                )
                if inserted:
                    prev = inserted.node_id

            plan.waves = dnm.compute_waves(plan.nodes)
            dag_session.dag_plan = plan
            self._logger.info("S5 Expand: split %s into 2 expert nodes", failed_node_id)
            return plan
        except Exception as exc:
            self._logger.warning("S5 Expand failed, manual retry: %s", exc)
            return None

    async def _call_llm_for_rewrite(
        self,
        failed_node: DagNode,
        dag_session: DagSession,
        instance_candidates: dict | None = None,
    available_agents: list[str] | None = None,
    ) -> str | None:
        """Phase 3: 通用 LLM rewrite — 优先用 llm_gateway, fallback planner_agent."""
        try:
            from agentportcore.engine.application.deps import llm_gateway
        except Exception:
            llm_gateway = None

        if llm_gateway is not None:
            complexity = getattr(dag_session.dag_plan, "complexity_level", "L2") or "L2"
            failed_descendants = self._collect_descendants(
                dag_session.dag_plan.nodes, failed_node.node_id
            )
            surviving = [n for n in dag_session.dag_plan.nodes if n.node_id not in failed_descendants]
            surviving_ids = {n.node_id for n in surviving}

            nodes_raw = "\n".join(
                f"  {n.node_id}: {n.agent_slug}, '{(n.description or '')[:60]}', deps={[d for d in n.depends_on if d in surviving_ids]}"
                for n in surviving
            ) or "  (no surviving nodes)"

            if instance_candidates:
                agents_raw = "\n".join(f"  {s}" for s in instance_candidates)
            elif self._available_agents_provider:
                try:
                    agents = self._available_agents_provider()
                    agents_raw = "\n".join(f"  {a}" for a in agents)
                except Exception:
                    agents_raw = "  (unknown)"
            else:
                agents_raw = "  (unknown)"

            memory_block = ""
            try:
                from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore

                store = ProceduralMemoryStore(uid=dag_session.uid or "default")
                query = f"{failed_node.agent_slug} {dag_session.last_error or ''}"
                memories = await store.retrieve(query, top_k=3)
                if memories:
                    lines = []
                    for m in memories:
                        content = m.content if hasattr(m, "content") else str(m)
                        lines.append(f"- {content[:300]}")
                    memory_block = "\nRelevant past experience:\n" + "\n".join(lines) + "\n"
            except Exception as mem_exc:
                logger.debug(f"replanner memory retrieval failed: {mem_exc}")

            prompt = _REWRITE_PROMPT.format(
                nodes_raw=nodes_raw,
                failed_id=failed_node.node_id,
                failed_agent=failed_node.agent_slug,
                failed_desc=(_best_desc(failed_node) or "")[:100],
                reason=(dag_session.last_error or "unknown")[:200],
                complexity=complexity,
                round=dag_session.replan_round,
                agents_raw=agents_raw,
                memory_block=memory_block,
            )
            try:
                text = await llm_gateway.invoke_text(prompt, temperature=0.2)
                return text.strip()
            except Exception as exc:
                logger.warning(f"Replanner S4 llm_gateway call failed: {exc}, trying planner_agent")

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
            f"  description: {_best_desc(failed_node)}",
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
            logger.warning(f"Replanner S4 planner_agent call failed: {exc}")
        return None


    @staticmethod
    def _collect_descendants(nodes: list[DagNode], root_id: str) -> set[str]:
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