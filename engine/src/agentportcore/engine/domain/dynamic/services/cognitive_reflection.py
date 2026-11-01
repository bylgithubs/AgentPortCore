"""Phase 29: CognitiveReflectionLoop — 认知反思层直接产出 DagPlanPatch.

与 Phase 18 SelfReflection 的关系:
  - Phase 18 SelfReflectionService → WaveReflection (定性诊断, 建议行动)
  - 本文件 CognitiveReflectionLoop → DagPlanPatch (结构化修改, 直接可用)
  - 两者互补: SelfReflection 是诊断层, CognitiveReflection 是可执行层

核心设计:
  1. 消费 WaveReflection + RunExperience (Phase 27) + SupervisorState (Phase 11)
  2. 用 LLM 做因果归因 (为什么失败/低效 → 哪些节点需要改)
  3. 输出 DagPlanPatch (dag.py Phase 12 已有), 由 DagPlanPatchApplicator V2 (Phase 30) 应用
  4. cognitive_plan_mutation_enabled=True 时自动触发 PatchApplicator 应用

Settings:
  enable_cognitive_reflection=False (默认)
  cognitive_reflection_interval_iterations=3
  cognitive_plan_mutation_enabled=False
  cognitive_mutation_conflict_strategy=latest_wins
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger


@dataclass
class CognitiveInsight:
    """Phase 29: 认知归因洞察 — 结构化诊断."""
    node_id: str = ""
    category: Literal["agent_mismatch", "structure_flaw", "dependency_missing", "parallelism_issue", "cost_anomaly", "latency_anomaly", "other"] = "other"
    confidence: float = 0.0
    evidence: str = ""
    suggested_action: str = ""
    target_nodes: list[str] = field(default_factory=list)


@dataclass
class CognitiveReflectionResult:
    """Phase 29: CognitiveReflectionLoop 完整产出."""
    iteration: int
    source: Literal["cognitive_reflection"] = "cognitive_reflection"
    confidence: float = 0.0
    insights: list[CognitiveInsight] = field(default_factory=list)
    suggested_plan_patch: Any = None
    should_apply_patch: bool = False
    rationale: str = ""
    elapsed_ms: float = 0.0
    reflected_at: float = field(default_factory=time.time)


class CognitiveReflectionLoop:
    """Phase 29: 认知反思循环.

    不直接 mutate DagPlan —— 只生成 DagPlanPatch. 应用由 DagPlanPatchApplicator V2 负责.
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        interval_iterations: int = 3,
        plan_mutation_enabled: bool = False,
        mutation_conflict_strategy: Literal["fail", "latest_wins", "merge", "conservative"] = "latest_wins",
        llm_enhance_enabled: bool = False,
    ) -> None:
        self.enabled = enabled
        self.interval_iterations = interval_iterations
        self.plan_mutation_enabled = plan_mutation_enabled
        self.mutation_conflict_strategy = mutation_conflict_strategy
        self.llm_enhance_enabled = llm_enhance_enabled
        self._insight_history: list[CognitiveInsight] = []
        self._llm: Any = None

    def _get_llm(self) -> Any | None:
        """Phase 29: LLM 延迟初始化 —— 复用 factory_adapter."""
        if self._llm is not None:
            return self._llm
        if not self.llm_enhance_enabled:
            return None
        try:
            from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
            factory = get_llm_factory()
            if factory is not None:
                self._llm = factory.create_llm()
        except Exception as exc:
            logger.debug("CognitiveReflectionLoop LLM unavailable: %s", exc)
        return self._llm

    async def _llm_attribution(
        self,
        *,
        dag_plan: Any,
        wave_results: list[dict[str, Any]],
        supervisor_state: Any | None = None,
    ) -> list[CognitiveInsight]:
        """Phase 29: LLM 增强的语义归因 —— 替代纯启发式.

        把执行结果转成结构化 prompt, 让 LLM 做模式归因.
        失败时 fallback 到启发式 insights.
        """
        llm = self._get_llm()
        if llm is None:
            return []

        try:
            node_map = getattr(dag_plan, "node_map", None) or {}
            node_statuses = {
                nid: getattr(n, "status", "unknown")
                for nid, n in node_map.items()
            }
            failed_nodes = [nid for nid, st in node_statuses.items() if st in ("failed", "error")]
            completed_nodes = [nid for nid, st in node_statuses.items() if st in ("completed", "success")]

            prompt_parts = [
                "You are an AI system architect performing cognitive reflection on a multi-agent DAG execution.",
                "Analyze the execution state and identify root causes of failures or bottlenecks.",
                "",
                f"**DAG Summary**: {len(node_map)} nodes, {len(getattr(dag_plan, 'waves', []) or [])} waves",
                f"**Failed Nodes**: {failed_nodes}",
                f"**Completed Nodes**: {completed_nodes}",
            ]
            if wave_results:
                prompt_parts.append(f"**Recent Wave Results**: {wave_results[-3:]}")
            prompt_parts.append("")
            prompt_parts.append("Return JSON array of insight objects with fields:")
            prompt_parts.append('  {"node_id": "...", "category": "agent_mismatch|latency_anomaly|dependency_issue|strategy_issue|other", "confidence": 0.0-1.0, "evidence": "...", "suggested_action": "..."}')

            prompt = "\n".join(prompt_parts)

            if hasattr(llm, "ainvoke"):
                resp = await llm.ainvoke(prompt)
            elif hasattr(llm, "arun"):
                resp = await llm.arun(prompt)
            else:
                return []

            text = getattr(resp, "content", str(resp))
            import re as _re
            json_match = _re.search(r"\[.*\]", text, _re.DOTALL)
            if not json_match:
                return []
            import json as _json
            parsed = _json.loads(json_match.group())
            insights: list[CognitiveInsight] = []
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                insights.append(CognitiveInsight(
                    node_id=str(item.get("node_id", "")),
                    category=str(item.get("category", "other")),
                    confidence=float(item.get("confidence", 0.5)),
                    evidence=str(item.get("evidence", "")),
                    suggested_action=str(item.get("suggested_action", "")),
                ))
            logger.debug("Phase 29 LLM attribution: %d insights", len(insights))
            return insights
        except Exception as exc:
            logger.debug("Phase 29 LLM attribution failed (fallback to heuristic): %s", exc)
            return []

    def should_trigger(self, iteration: int) -> bool:
        """Phase 29: 是否在当前 Supervisor 迭代触发认知反思."""
        if not self.enabled:
            return False
        if iteration <= 0:
            return False
        return iteration % self.interval_iterations == 0

    async def reflect(
        self,
        *,
        iteration: int,
        dag_plan: Any,
        supervisor_state: Any | None = None,
        wave_reflections: list[Any] | None = None,
        run_experience: Any | None = None,
        wave_results: list[dict[str, Any]] | None = None,
    ) -> CognitiveReflectionResult:
        """Phase 29: 执行认知反思 — 生成 DagPlanPatch."""
        t0 = time.time()
        result = CognitiveReflectionResult(iteration=iteration)

        if not self.enabled:
            result.elapsed_ms = (time.time() - t0) * 1000
            return result

        # Step 1: 诊断归因 — LLM 优先, 启发式 fallback, 两者合并去重
        llm_insights = await self._llm_attribution(
            dag_plan=dag_plan,
            wave_results=wave_results or [],
            supervisor_state=supervisor_state,
        )
        heuristic_insights = self._extract_insights(
            dag_plan=dag_plan,
            wave_results=wave_results or [],
            wave_reflections=wave_reflections or [],
            supervisor_state=supervisor_state,
        )

        # 合并: LLM insights 优先, 启发式补充, 按 node_id 去重 (高 confidence 保留)
        _insight_map: dict[str, CognitiveInsight] = {}
        for ins in llm_insights:
            _insight_map[ins.node_id] = ins
        for ins in heuristic_insights:
            existing = _insight_map.get(ins.node_id)
            if existing is None or ins.confidence > existing.confidence:
                _insight_map[ins.node_id] = ins
        insights = list(_insight_map.values())
        result.insights = insights
        self._insight_history.extend(insights)

        if not insights:
            result.confidence = 0.0
            result.rationale = "no_pattern_detected"
            result.elapsed_ms = (time.time() - t0) * 1000
            return result

        result.confidence = min(1.0, sum(i.confidence for i in insights) / len(insights))

        # Step 2: 生成 DagPlanPatch — 把洞察转为结构化 Patch
        patch = self._insights_to_patch(dag_plan, insights)
        result.suggested_plan_patch = patch
        result.should_apply_patch = self.plan_mutation_enabled and patch is not None
        result.rationale = f"cognitive_reflection: {len(insights)} insights, confidence={result.confidence:.2f}"

        elapsed = (time.time() - t0) * 1000
        result.elapsed_ms = elapsed

        logger.info(
            f"Phase 29 CognitiveReflection: iter={iteration}, insights={len(insights)}, "
            f"confidence={result.confidence:.2f}, patch={'yes' if patch else 'no'}, elapsed={elapsed:.1f}ms"
        )

        return result

    def _extract_insights(
        self,
        *,
        dag_plan: Any,
        wave_results: list[dict[str, Any]],
        wave_reflections: list[Any],
        supervisor_state: Any | None,
    ) -> list[CognitiveInsight]:
        """Phase 29: 从执行历史提取模式化洞察 (启发式, LLM 可增强)."""
        insights: list[CognitiveInsight] = []
        node_map = getattr(dag_plan, "node_map", None) or {}

        # 模式 1: 连续失败的节点 → agent_mismatch
        consecutive_failures: dict[str, int] = {}
        for wr in wave_results:
            for fr in wr.get("failed_node_ids", []) if isinstance(wr, dict) else []:
                consecutive_failures[fr] = consecutive_failures.get(fr, 0) + 1

        for nid, count in consecutive_failures.items():
            if count >= 2:
                insights.append(CognitiveInsight(
                    node_id=nid,
                    category="agent_mismatch",
                    confidence=min(0.95, 0.5 + count * 0.15),
                    evidence=f"node_failed_{count}_consecutive_times",
                    suggested_action=f"try_fallback_agent_for_{nid}",
                ))

        # 模式 2: 延迟异常节点
        for wr in wave_results:
            if isinstance(wr, dict):
                for node_result in wr.get("node_results", []) or []:
                    if isinstance(node_result, dict) and node_result.get("latency_ms", 0) > 30000:
                        insights.append(CognitiveInsight(
                            node_id=node_result.get("node_id", ""),
                            category="latency_anomaly",
                            confidence=0.6,
                            evidence=f"latency={node_result.get('latency_ms', 0):.0f}ms",
                            suggested_action="consider_parallel_decomposition",
                        ))

        # 模式 3: WaveReflection 中的 issues 直接转为 insight
        for wr in wave_reflections or []:
            issues = getattr(wr, "issues", []) or []
            for issue in issues:
                issue_type = getattr(issue, "issue_type", "other")
                category_map: dict[str, str] = {
                    "agent_mismatch": "agent_mismatch",
                    "plan_structure": "structure_flaw",
                    "cost_overrun": "cost_anomaly",
                    "latency_overrun": "latency_anomaly",
                }
                insights.append(CognitiveInsight(
                    node_id=getattr(issue, "node_id", "") or "",
                    category=category_map.get(issue_type, "other"),
                    confidence=getattr(wr, "confidence", 0.5),
                    evidence=getattr(issue, "description", ""),
                    suggested_action=getattr(issue, "suggested_fix", ""),
                ))

        return insights

    def _insights_to_patch(self, dag_plan: Any, insights: list[CognitiveInsight]) -> Any:
        """Phase 29: 把 CognitiveInsight 转为 DagPlanPatch (dag.py 已有)."""
        try:
            from agentportcore.engine.domain.entities.dag import DagNodePatch, DagPlanPatch
        except Exception as e:
            logger.warning(f"Phase 29 CognitiveReflection: DagNodePatch import 失败 {e}")
            return None

        patch = DagPlanPatch(
            patch_reason=f"cognitive_reflection: {len(insights)} insights",
        )

        node_map = getattr(dag_plan, "node_map", None) or {}

        for insight in insights:
            if not insight.node_id or insight.node_id not in node_map:
                continue

            node = node_map[insight.node_id]
            node_patch = DagNodePatch(node_id=insight.node_id, patch_reason=insight.evidence[:200])

            if insight.category == "agent_mismatch":
                node_patch.status = "pending"
                patch.modified_nodes[insight.node_id] = node_patch
            elif insight.category == "structure_flaw":
                node_patch.status = "pending"
                patch.modified_nodes[insight.node_id] = node_patch
            elif insight.category == "latency_anomaly":
                patch.modified_nodes[insight.node_id] = node_patch

        return patch if patch.modified_nodes or patch.added_nodes or patch.removed_node_ids else None