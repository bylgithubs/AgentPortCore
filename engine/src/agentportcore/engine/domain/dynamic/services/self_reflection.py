"""Phase 18: Self-Reflection Loop — Supervisor 循环中的自主反思层.

双层决策架构:
  Layer A — MetaCognition 规则层 (Phase 9 已有, 保留)
    高频、零额外 LLM 调用、启发式评分 — 作为反思触发基准
    在 MetaCognition score < reflection_trigger_threshold 时触发 Layer B

  Layer B — QualitativeReflector LLM 语义反思层 (本文件新增)
    低频、单次 LLM 调用、结构化 JSON 输出 — 对当前 Plan/执行状态做语义级诊断
    输出 WaveReflection, 信号回流 SupervisorLoop:
      - reflection_inject_to_adapt=True → unified_orchestrator ADAPT 分支 reflect_node 时注入 REFLECTION_HINT
      - reflection_inject_to_replan=True → REPLAN 分支 BatchReplanner 注入 reflection_context

反思信号注入 Blackboard.shared 层, Phase 13 TieredBlackboard 自动可见.

与 Phase 9 MetaCognitionService 的关系:
  - 不替换, 叠加 — MetaCognition 是定量层 (规则, fast-path), Reflection 是定性层 (LLM, slow-path)
  - 统一入口: SelfReflectionService.reflect(meta_cog_signal, ...) → WaveReflection
  - confidence >= reflection_confidence_for_override 时可覆盖 Supervisor 原始决策

Settings:
  enable_reflection_loop=False (默认)
  reflection_trigger_threshold=0.5
  reflection_inject_to_adapt=True
  reflection_inject_to_replan=True
  reflection_confidence_for_override=0.7
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger


ReflectionIssueType = Literal[
    "agent_mismatch",       # Agent 能力与任务不匹配
    "plan_structure",       # 计划结构缺陷 (节点太少/太多/依赖不合理)
    "cost_overrun",         # 成本超预估
    "latency_overrun",      # 延迟超预估
    "blackboard_staleness", # Blackboard 关键数据未及时更新
    "recursion_risk",       # 递归/循环风险
    "other",
]

ReflectionAction = Literal[
    "CONTINUE",   # 继续执行, 但需留意
    "REPLAN",     # 局部重规划
    "ADAPT",      # 整体重新规划
    "REFINE",     # 精细化 (追加节点 / 调整依赖)
    "ABORT",      # 建议中止
]


@dataclass
class ReflectionIssue:
    """Phase 18: 单个反思发现."""
    issue_type: ReflectionIssueType
    severity: Literal["info", "warning", "error"] = "warning"
    node_id: str | None = None
    agent_slug: str | None = None
    description: str = ""
    suggested_fix: str = ""


@dataclass
class WaveReflection:
    """Phase 18: 完整的反思产出 — unified_orchestrator 消费."""
    wave_index: int
    iteration: int
    source: Literal["meta_cognition", "llm_reflect", "hybrid"] = "hybrid"
    confidence: float = 0.0
    suggested_action: ReflectionAction = "CONTINUE"
    summary: str = ""
    issues: list[ReflectionIssue] = field(default_factory=list)
    reflection_context: dict[str, Any] = field(default_factory=dict)
    reflection_hint_for_adapt: str = ""
    reflection_hint_for_replan: str = ""
    reflected_at: float = field(default_factory=time.time)

    @property
    def should_override_decision(self, threshold: float = 0.7) -> bool:
        return self.confidence >= threshold and self.suggested_action != "CONTINUE"


# ── QualitativeReflector (LLM 语义反思层) ─────────────────────

class QualitativeReflector:
    """Phase 18 Layer B: LLM 驱动的语义反思 — 低频、结构化 JSON 输出."""

    _PROMPT_TEMPLATE = """You are a critical Plan Execution Reflector. Analyze the current Plan execution state
and produce a structured reflection as JSON.

Rules:
  1. Be specific about which nodes/agents are problematic and why.
  2. suggested_action MUST be one of: CONTINUE, REPLAN, ADAPT, REFINE, ABORT.
  3. confidence is 0.0-1.0 (how confident you are in this reflection).
  4. Output ONLY valid JSON, no other text.

Input context:
  user_query: {query}
  complexity_level: {complexity}
  iteration: {iteration} / {max_iterations}
  meta_cognition_score: {meta_cog_score}
  meta_cognition_signal: {meta_cog_signal}
  current_wave: {wave_index}
  completed_nodes: {completed}
  failed_nodes: {failed}
  dag_plan_nodes: {nodes}
  blackboard_summary: {blackboard_summary}
  replan_count: {replan_count}

Output format:
{{
  "confidence": 0.0-1.0,
  "suggested_action": "CONTINUE|REPLAN|ADAPT|REFINE|ABORT",
  "summary": "1 sentence summary of reflection",
  "issues": [
    {{"issue_type": "...", "severity": "info|warning|error", "node_id": "...", "agent_slug": "...", "description": "...", "suggested_fix": "..."}}
  ],
  "reflection_hint_for_adapt": "What the planner should know when re-planning the whole DAG",
  "reflection_hint_for_replan": "What BatchReplanner should know when doing local re-planning"
}}"""

    def __init__(self) -> None:
        self._llm: Any = None
        self._prompt_loader: Any = None

    def _get_llm(self) -> Any | None:
        if self._llm is not None:
            return self._llm
        try:
            from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
            factory = get_llm_factory()
            if factory is not None:
                self._llm = factory.create_llm()
        except Exception as exc:
            logger.debug("QualitativeReflector LLM unavailable: %s", exc)
        return self._llm

    async def reflect(
        self,
        *,
        query: str,
        complexity_level: str,
        iteration: int,
        max_iterations: int,
        meta_cog_score: float,
        meta_cog_signal: dict[str, Any],
        wave_index: int,
        completed_nodes: list[str],
        failed_nodes: list[str],
        dag_plan: Any,
        blackboard_summary: str,
        replan_count: int,
    ) -> WaveReflection | None:
        llm = self._get_llm()
        if llm is None:
            return None

        nodes_desc = []
        if dag_plan is not None:
            for n in getattr(dag_plan, "nodes", []) or []:
                nodes_desc.append(
                    f"{getattr(n, 'node_id', '?')}(agent={getattr(n, 'agent_slug', '?')}, status={getattr(n, 'status', '?')})"
                )

        prompt = self._PROMPT_TEMPLATE.format(
            query=query[:500],
            complexity=complexity_level,
            iteration=iteration,
            max_iterations=max_iterations,
            meta_cog_score=meta_cog_score,
            meta_cog_signal=str(meta_cog_signal)[:500],
            wave_index=wave_index,
            completed=completed_nodes,
            failed=failed_nodes,
            nodes="; ".join(nodes_desc[:30]),
            blackboard_summary=blackboard_summary[:500],
            replan_count=replan_count,
        )

        try:
            raw = await self._call_llm(llm, prompt)
            import json
            parsed = json.loads(self._extract_json(raw))
            return self._parse(parsed, wave_index, iteration)
        except Exception as exc:
            logger.warning("QualitativeReflector LLM reflection failed: %s", exc)
            return None

    async def _call_llm(self, llm: Any, prompt: str) -> str:
        if hasattr(llm, "ainvoke"):
            resp = await llm.ainvoke(prompt)
            return str(getattr(resp, "content", resp))
        if hasattr(llm, "invoke"):
            resp = llm.invoke(prompt)
            return str(getattr(resp, "content", resp))
        if callable(llm):
            result = llm(prompt)
            if hasattr(result, "__await__"):
                result = await result
            return str(result)
        raise RuntimeError("LLM client has no invoke/ainvoke method")

    @staticmethod
    def _extract_json(raw: str) -> str:
        import re
        match = re.search(r"\{[\s\S]*\}", raw)
        return match.group(0) if match else raw

    @staticmethod
    def _parse(parsed: dict[str, Any], wave_index: int, iteration: int) -> WaveReflection:
        issues: list[ReflectionIssue] = []
        for issue_data in parsed.get("issues", []) or []:
            try:
                issues.append(ReflectionIssue(
                    issue_type=issue_data.get("issue_type", "other"),
                    severity=issue_data.get("severity", "warning"),
                    node_id=issue_data.get("node_id"),
                    agent_slug=issue_data.get("agent_slug"),
                    description=issue_data.get("description", ""),
                    suggested_fix=issue_data.get("suggested_fix", ""),
                ))
            except Exception:
                continue

        return WaveReflection(
            wave_index=wave_index,
            iteration=iteration,
            source="llm_reflect",
            confidence=float(parsed.get("confidence", 0.0)),
            suggested_action=parsed.get("suggested_action", "CONTINUE"),
            summary=parsed.get("summary", ""),
            issues=issues,
            reflection_context={
                "llm_confidence": float(parsed.get("confidence", 0.0)),
                "llm_raw_issues_count": len(issues),
            },
            reflection_hint_for_adapt=parsed.get("reflection_hint_for_adapt", ""),
            reflection_hint_for_replan=parsed.get("reflection_hint_for_replan", ""),
        )


# ── SelfReflectionService 统一入口 ────────────────────────────

class SelfReflectionService:
    """Phase 18: 反思服务统一入口 — 封装双层 (MetaCognition + QualitativeReflector).

    消费侧: SupervisorLoop 在 supervise_node 中调用 reflect(), 将 WaveReflection 注入决策.
    """

    def __init__(self) -> None:
        self._qualitative: QualitativeReflector | None = None

    def _get_settings(self) -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings
            return get_settings()
        except Exception:
            return None

    def _ensure_qualitative(self) -> QualitativeReflector:
        if self._qualitative is None:
            self._qualitative = QualitativeReflector()
        return self._qualitative

    async def reflect(
        self,
        *,
        query: str = "",
        complexity_level: str = "L2",
        iteration: int = 0,
        max_iterations: int = 20,
        meta_cog_score: float = 1.0,
        meta_cog_signal: dict[str, Any] | None = None,
        wave_index: int = 0,
        completed_nodes: list[str] | None = None,
        failed_nodes: list[str] | None = None,
        dag_plan: Any = None,
        blackboard_summary: str = "",
        replan_count: int = 0,
    ) -> WaveReflection | None:
        s = self._get_settings()
        if s is None or not getattr(s, "enable_reflection_loop", False):
            return None

        threshold = getattr(s, "reflection_trigger_threshold", 0.5)
        confidence_threshold = getattr(s, "reflection_confidence_for_override", 0.7)

        meta_cog_signal = meta_cog_signal or {}
        completed_nodes = completed_nodes or []
        failed_nodes = failed_nodes or []

        if meta_cog_score >= threshold and not failed_nodes:
            return WaveReflection(
                wave_index=wave_index,
                iteration=iteration,
                source="meta_cognition",
                confidence=meta_cog_score,
                suggested_action="CONTINUE",
                summary="MetaCognition score above threshold, skipping LLM reflection",
                issues=[],
            )

        qualitative = self._ensure_qualitative()
        llm_reflection = await qualitative.reflect(
            query=query,
            complexity_level=complexity_level,
            iteration=iteration,
            max_iterations=max_iterations,
            meta_cog_score=meta_cog_score,
            meta_cog_signal=meta_cog_signal,
            wave_index=wave_index,
            completed_nodes=completed_nodes,
            failed_nodes=failed_nodes,
            dag_plan=dag_plan,
            blackboard_summary=blackboard_summary,
            replan_count=replan_count,
        )

        if llm_reflection is None:
            return WaveReflection(
                wave_index=wave_index,
                iteration=iteration,
                source="meta_cognition",
                confidence=meta_cog_score,
                suggested_action="CONTINUE",
                summary="LLM reflection unavailable, falling back to MetaCognition",
                issues=[],
            )

        hybrid_confidence = max(meta_cog_score * 0.3, llm_reflection.confidence)

        reflection = WaveReflection(
            wave_index=wave_index,
            iteration=iteration,
            source="hybrid",
            confidence=hybrid_confidence,
            suggested_action=llm_reflection.suggested_action,
            summary=llm_reflection.summary,
            issues=[
                *llm_reflection.issues,
                ReflectionIssue(
                    issue_type="other",
                    severity="info",
                    description=f"MetaCognition score={meta_cog_score:.3f}, LLM confidence={llm_reflection.confidence:.3f}",
                ),
            ],
            reflection_context={
                **llm_reflection.reflection_context,
                "meta_cog_score": meta_cog_score,
                "confidence_threshold_for_override": confidence_threshold,
            },
            reflection_hint_for_adapt=llm_reflection.reflection_hint_for_adapt,
            reflection_hint_for_replan=llm_reflection.reflection_hint_for_replan,
        )

        logger.info(
            "SelfReflection: action=%s, confidence=%.3f, issues=%d, should_override=%s",
            reflection.suggested_action,
            reflection.confidence,
            len(reflection.issues),
            reflection.should_override_decision(confidence_threshold),
        )
        return reflection

    def inject_into_blackboard(
        self,
        reflection: WaveReflection,
        blackboard: Any,
    ) -> None:
        """将反思信号注入 TieredBlackboard.shared 层."""
        if blackboard is None:
            return
        try:
            tiered_put = getattr(blackboard, "put", None)
            if callable(tiered_put):
                tiered_put(
                    f"reflection_iter_{reflection.iteration}",
                    {
                        "suggested_action": reflection.suggested_action,
                        "confidence": reflection.confidence,
                        "issues_count": len(reflection.issues),
                        "summary": reflection.summary,
                        "override": reflection.should_override_decision(
                            self._get_settings().reflection_confidence_for_override
                            if self._get_settings() else 0.7
                        ),
                    },
                    tier="shared",
                )
        except Exception as exc:
            logger.debug("SelfReflection inject blackboard failed: %s", exc)