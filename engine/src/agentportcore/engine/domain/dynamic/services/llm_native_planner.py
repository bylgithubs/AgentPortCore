from __future__ import annotations

import json
import logging
from typing import Any

from agentportcore.contracts.ports import NativePlannerPort
from agentportcore.engine.domain.value_objects.planner import PlannerNode, PlannerOutput
from loguru import logger

try:
    from .llm_native_planner_prompts import (
        BASELINE_ADAPT_PROMPT,
        LLM_CONDITIONAL_PROMPT,
        META_COGNITION_PROMPT,
        NATIVE_PLANNER_SYSTEM_PROMPT,
        NATIVE_PLANNER_USER_PROMPT,
    )
except ImportError:
    from agentportcore.engine.domain.dynamic.services.llm_native_planner_prompts import (
        BASELINE_ADAPT_PROMPT,
        LLM_CONDITIONAL_PROMPT,
        META_COGNITION_PROMPT,
        NATIVE_PLANNER_SYSTEM_PROMPT,
        NATIVE_PLANNER_USER_PROMPT,
    )


class NativeLLMPlanner(NativePlannerPort):
    """Phase 6: LLM 原生规划器 — 直接让 LLM 生成拓扑合法的 DAG Plan JSON.

    消费 contracts.ports.NativePlannerPort, 被 DagPlanBuilderV2.build_native_plan() 调用.
    """

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(__name__)

    async def plan(
        self,
        user_query: str,
        *,
        available_agents: list[dict[str, Any]] | None = None,
        complexity_level: str | None = None,
    ) -> PlannerOutput | None:
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
        except Exception:
            settings = None

        temp = getattr(settings, "native_planner_temperature", 0.1) if settings else 0.1
        max_tok = getattr(settings, "native_planner_max_tokens", 4096) if settings else 4096

        agents_raw = self._format_agents(available_agents)
        federation_hint = self._format_federation_hint(settings)

        # Phase 16: CausalGraph 模式检查
        causal_mode = False
        try:
            if settings is not None and getattr(settings, "enable_causal_graph", False):
                causal_mode = True
        except Exception:
            pass

        prompt = NATIVE_PLANNER_USER_PROMPT.format(
            user_query=user_query[:1500],
            complexity=complexity_level or "L2",
            agents_raw=agents_raw,
            federation_hint=federation_hint,
        )

        text = await self._call_llm(prompt, temp=temp, max_tokens=max_tok, system=NATIVE_PLANNER_SYSTEM_PROMPT)
        if text is None:
            return None
        return self._parse_planner_output(text)

    async def plan_with_baseline(
        self,
        user_query: str,
        baseline_plan: Any | None,
        *,
        similarity: float | None = None,
        available_agents: list[dict[str, Any]] | None = None,
    ) -> PlannerOutput | None:
        if baseline_plan is None:
            return await self.plan(user_query, available_agents=available_agents)

        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
        except Exception:
            settings = None

        max_new = getattr(settings, "plan_memory_adaptation_max_new_nodes", 3) if settings else 3

        nodes_raw = "\n".join(
            f'  {n.node_id}: agent={n.agent_slug}, desc="{(n.description or "")[:60]}", deps={list(n.depends_on)}'
            for n in getattr(baseline_plan, "nodes", [])
        ) or "  (empty baseline)"

        agents_raw = self._format_agents(available_agents)
        max_total = len(getattr(baseline_plan, "nodes", [])) + max_new

        prompt = BASELINE_ADAPT_PROMPT.format(
            user_query=user_query[:1000],
            baseline_query=getattr(baseline_plan, "description", "")[:200],
            similarity=similarity or 0.0,
            nodes_raw=nodes_raw,
            agents_raw=agents_raw,
            max_new=max_new,
            max_total=max_total,
        )

        text = await self._call_llm(prompt, temp=0.1, max_tokens=2048)
        if text is None:
            return None
        return self._parse_planner_output(text)

    @staticmethod
    async def _call_llm(
        prompt: str,
        *,
        temp: float = 0.1,
        max_tokens: int = 4096,
        system: str | None = None,
    ) -> str | None:
        try:
            from agentportcore.engine.application.deps import llm_gateway
            kwargs: dict[str, Any] = {"temperature": temp}
            if system:
                kwargs["system_prompt"] = system
            if max_tokens and max_tokens < 16384:
                kwargs["max_tokens"] = max_tokens
            text = await llm_gateway.invoke_text(prompt, **kwargs)
            return text.strip() if text else None
        except Exception as exc:
            logger.warning(f"NativePlanner LLM call failed: {exc}")
            return None

    @staticmethod
    def _parse_planner_output(text: str) -> PlannerOutput | None:
        json_str = text.strip()
        if json_str.startswith("```"):
            json_str = json_str.strip("```json").strip("```").strip()
        try:
            data = json.loads(json_str)
        except (json.JSONDecodeError, TypeError):
            logger.warning(f"NativePlanner JSON parse failed: {text[:200]}")
            return None

        nodes_raw = data.get("nodes", [])
        if not nodes_raw:
            return None

        nodes: list[PlannerNode] = []
        for i, nr in enumerate(nodes_raw):
            if not isinstance(nr, dict):
                continue
            nid = nr.get("node_id") or f"n{i+1}"
            nodes.append(PlannerNode(
                node_id=str(nid),
                agent_slug=str(nr.get("agent_slug", "")),
                description=str(nr.get("description", "")),
                task_description=(nr.get("task_description") or "") or None,
                depends_on=list(nr.get("depends_on", []) or []),
                execution_mode_hint=(nr.get("execution_mode_hint") or None),
                priority=int(nr.get("priority", 50) or 50),
                condition_expr=(nr.get("condition_expr") or None),
                condition_hint=(nr.get("condition_hint") or None),
                output_key=(nr.get("output_key") or None),
            ))

        if not nodes:
            return None

        # Phase 16: causal_edges 解析
        causal_edges_raw = data.get("causal_edges", [])
        causal_edges_parsed = []
        for ce in causal_edges_raw:
            if not isinstance(ce, dict):
                continue
            fid = ce.get("from_node_id", ce.get("from", ""))
            tid = ce.get("to_node_id", ce.get("to", ""))
            etype = ce.get("edge_type", "depends_on")
            cexpr = ce.get("condition_expr")
            mloops = ce.get("max_loops")
            causal_edges_parsed.append({
                "from_node_id": fid, "to_node_id": tid,
                "edge_type": etype, "condition_expr": cexpr,
                "max_loops": mloops,
            })

        output = PlannerOutput(
            nodes=nodes,
            reasoning=str(data.get("reasoning", "")),
            primary_agent=str(data.get("primary_agent", "")),
            plan_type=str(data.get("plan_type", "dag")),
            causal_edges=causal_edges_parsed,
        )

        if not output.is_valid_topology():
            logger.warning("NativePlanner output has invalid topology — will attempt repair")

        return output

    @staticmethod
    def _format_agents(agents: list[dict[str, Any]] | None) -> str:
        if not agents:
            return "  (no agents provided — LLM picks freely)"
        lines: list[str] = []
        for a in agents[:20]:
            if isinstance(a, str):
                lines.append(f"  {a}")
            elif isinstance(a, dict):
                slug = a.get("slug") or a.get("agent_slug") or ""
                desc = a.get("description") or a.get("capability") or ""
                if slug:
                    lines.append(f"  {slug}: {str(desc)[:80]}")
        return "\n".join(lines) if lines else "  (empty)"

    @staticmethod
    def _format_federation_hint(settings: Any) -> str:
        if settings is None or not getattr(settings, "enable_federated_plan_coordination", False):
            return ""
        return "\nFederation enabled: you MAY assign agent_slugs from federated endpoints. Tag execution_mode_hint='federated' for cross-engine nodes."