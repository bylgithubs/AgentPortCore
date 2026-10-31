from __future__ import annotations

import json
import logging
from typing import Any

try:
    from .llm_native_planner_prompts import LLM_CONDITIONAL_PROMPT
except ImportError:
    from agentportcore.engine.domain.dynamic.services.llm_native_planner_prompts import LLM_CONDITIONAL_PROMPT


class LLMConditionalEvaluator:
    """Phase 7: LLM 条件分支求值器.

    与 ConditionalExpressionEvaluator 互补：
    - 传统表达式引擎: 处理确定性条件 (field == value, score > threshold)
    - 本 LLM 求值器: 处理自然语言条件 (判断用户意图、语义分歧)
    """

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(__name__)

    async def evaluate(
        self,
        *,
        condition_hint: str | None,
        branches: dict[str, str] | None,
        context: dict[str, Any] | None = None,
    ) -> tuple[str | None, float]:
        """返回 (branch_key, confidence). 置信度低于阈值 → (None, 0.0)."""
        if not condition_hint or not branches:
            return None, 0.0

        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            if not settings.enable_llm_conditional:
                return None, 0.0
            threshold = settings.llm_conditional_confidence_threshold
            max_tok = settings.llm_conditional_max_tokens
        except Exception:
            threshold = 0.7
            max_tok = 512

        context_raw = "\n".join(
            f"  {k}: {str(v)[:120]}" for k, v in (context or {}).items()
        ) or "  (no context)"
        branches_raw = "\n".join(
            f"  {k}: {str(v)[:80]}" for k, v in branches.items()
        ) or "  (no branches)"

        prompt = LLM_CONDITIONAL_PROMPT.format(
            context_raw=context_raw[:1200],
            condition_hint=condition_hint,
            branches_raw=branches_raw,
        )

        try:
            from agentportcore.engine.application.deps import llm_gateway
            text = await llm_gateway.invoke_text(prompt, temperature=0.1, max_tokens=max_tok)
        except Exception as exc:
            self._logger.warning(f"LLMConditionalEvaluator LLM call failed: {exc}")
            return None, 0.0

        if not text:
            return None, 0.0

        json_str = text.strip()
        if json_str.startswith("```"):
            json_str = json_str.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            data = json.loads(json_str)
        except Exception:
            return None, 0.0

        branch = data.get("branch")
        confidence = float(data.get("confidence", 0.0) or 0.0)
        if branch is None or not isinstance(branch, str):
            return None, 0.0
        if branch not in branches:
            return None, confidence
        if confidence < threshold:
            return None, confidence

        return branch, confidence
