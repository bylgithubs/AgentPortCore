from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.domain.entities.dag import DagPlan


@dataclass
class MetaCognitionDecision:
    action: str = "continue"
    confidence: float = 0.0
    reason: str = ""
    suggestion: str = ""


@dataclass
class WaveProgress:
    wave_index: int
    success_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    total_latency_ms: float = 0.0
    node_status: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


class MetaCognitionService:
    """Phase 9: DAG 执行过程元认知评估.

    每个 wave 完成后评估:
    - 继续执行 (continue)
    - 提前结束 (finish_early): 大部分节点已成功, 剩余影响小
    - 触发 Replanner (replan): 失败率高 / 重复模式
    - 触发 Expand (expand): 原始计划覆盖不足
    - 请求 HITL (hitl): 异常高风险

    双层决策:
    1. 规则层 (快速 + 可靠) — 高频路径, 无 LLM 调用
    2. LLM 层 (语义判断) — 低频分支, 需 enable_meta_cognition_llm=True
    """

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(__name__)
        self._decision_log: list[MetaCognitionDecision] = []
        self._consecutive_failures: int = 0
        self._current_wave: int = -1

    async def evaluate_after_wave(
        self,
        plan: DagPlan,
        wave_index: int,
        progress: WaveProgress,
    ) -> MetaCognitionDecision:
        # Phase 9 开关
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            if not settings.enable_meta_cognition:
                return MetaCognitionDecision(action="continue")
        except Exception:
            settings = None

        total_in_wave = max(1, progress.success_count + progress.failed_count + progress.skipped_count)
        fail_rate = progress.failed_count / total_in_wave
        skip_rate = progress.skipped_count / total_in_wave
        is_last_wave = wave_index >= plan.estimated_total_waves - 1

        # ── 规则层 ──
        if fail_rate >= 0.8:
            decision = MetaCognitionDecision(
                action="replan", confidence=0.9,
                reason=f"fail_rate={fail_rate:.0%} in wave {wave_index}",
                suggestion="Trigger Replanner S1-4",
            )
            self._log(decision)
            return decision

        if is_last_wave and fail_rate < 0.3:
            decision = MetaCognitionDecision(action="continue", confidence=0.8, reason="last wave finishing")
            self._log(decision)
            return decision

        if skip_rate >= 0.7 and progress.success_count == 0:
            decision = MetaCognitionDecision(
                action="hitl", confidence=0.75,
                reason="all nodes skipped (condition evaluation may be wrong)",
                suggestion="HITL: verify conditions",
            )
            self._log(decision)
            return decision

        # ── LLM 层 (条件启用) ──
        if settings and getattr(settings, "enable_meta_cognition_llm", False):
            try:
                decision = await self._llm_evaluate(plan, wave_index, progress)
                self._log(decision)
                return decision
            except Exception as exc:
                self._logger.warning(f"MetaCognition LLM layer failed: {exc}")

        decision = MetaCognitionDecision(action="continue", confidence=0.6, reason="rules ok")
        self._log(decision)
        return decision

    def decision_log(self) -> list[MetaCognitionDecision]:
        return list(self._decision_log)

    def _log(self, decision: MetaCognitionDecision) -> None:
        self._decision_log.append(decision)
        self._logger.info(
            "MetaCognition: action=%s conf=%.2f reason=%s",
            decision.action, decision.confidence, decision.reason[:60],
        )

    async def _llm_evaluate(
        self, plan: DagPlan, wave_index: int, progress: WaveProgress,
    ) -> MetaCognitionDecision:
        try:
            from agentportcore.engine.application.deps import llm_gateway
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            max_tok = settings.meta_cognition_max_tokens
            from agentportcore.engine.domain.dynamic.services.llm_native_planner_prompts import META_COGNITION_PROMPT
        except Exception:
            return MetaCognitionDecision(action="continue", confidence=0.5, reason="llm unavailable")

        nodes_raw = "\n".join(
            f"  {n.node_id}: {n.agent_slug} dep={list(n.depends_on)}"
            for n in plan.nodes[:20]
        )

        errors_raw = "\n".join(f"  {e}" for e in progress.errors[:5]) or "  (no errors)"

        prompt = META_COGNITION_PROMPT.format(
            success_count=progress.success_count,
            failed_count=progress.failed_count,
            skipped_count=progress.skipped_count,
            wave_count=wave_index + 1,
            total_latency_ms=f"{progress.total_latency_ms:.0f}",
            nodes_raw=nodes_raw[:1200],
            errors_raw=errors_raw[:800],
        )

        text = await llm_gateway.invoke_text(prompt, temperature=0.1, max_tokens=max_tok)
        if not text:
            return MetaCognitionDecision(action="continue", confidence=0.5)
        json_str = text.strip()
        if json_str.startswith("```"):
            json_str = json_str.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            data = json.loads(json_str)
            return MetaCognitionDecision(
                action=str(data.get("action", "continue")),
                confidence=float(data.get("confidence", 0.5)),
                reason=str(data.get("reason", ""))[:120],
                suggestion=str(data.get("suggestion", ""))[:200],
            )
        except Exception:
            return MetaCognitionDecision(action="continue", confidence=0.5)
