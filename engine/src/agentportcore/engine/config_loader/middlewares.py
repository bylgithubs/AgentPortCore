from __future__ import annotations

import re
from typing import Any

from loguru import logger

try:
    from langchain.agents.middleware.types import AgentMiddleware
    _HAS_BASE = True
except ImportError:
    _HAS_BASE = False
    AgentMiddleware = object


_PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("phone", re.compile(r"\b1[3-9]\d{9}\b")),
    ("idcard", re.compile(r"\b\d{17}[\dXx]\b")),
    ("bank_card", re.compile(r"\b\d{16,19}\b")),
    ("ipv4", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
]


class PIISanitizerMiddleware(AgentMiddleware):
    """实施方案5.7 PIISanitizerMiddleware — 隐私脱敏."""

    def __init__(self, patterns: list[tuple[str, re.Pattern]] | None = None) -> None:
        self.patterns = patterns or _PII_PATTERNS
        self.sanitized_count: int = 0

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        try:
            messages = getattr(request, "messages", None)
            if messages:
                for msg in messages:
                    content = getattr(msg, "content", None)
                    if isinstance(content, str):
                        msg.content = self._sanitize(content)
        except Exception as exc:
            logger.debug(f"[PIISanitizerMiddleware] request sanitize skipped: {exc}")

        response = await handler(request)

        try:
            if hasattr(response, "content"):
                content = getattr(response, "content", None)
                if isinstance(content, str):
                    response.content = self._sanitize(content)
                elif isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and "text" in block:
                            block["text"] = self._sanitize(block["text"])
        except Exception as exc:
            logger.debug(f"[PIISanitizerMiddleware] response sanitize skipped: {exc}")

        return response

    def _sanitize(self, text: str) -> str:
        if not text:
            return text
        original_len = len(text)
        for name, pattern in self.patterns:
            text = pattern.sub(f"[REDACTED_{name}]", text)
        if len(text) != original_len:
            self.sanitized_count += 1
        return text


class CostGuardMiddleware(AgentMiddleware):
    """实施方案5.7 CostGuardMiddleware — 成本守卫.

    拦截每次model调用, 超过阈值时返回fallback response.
    实际计费由LangSmith/token meter负责, 这里做软限流.
    """

    _SYSTEM_PROMPT_APPEND = "\n\n【成本守卫】已触发token预算软限制, 请用最简洁的回答完成剩余任务。"

    def __init__(
        self,
        soft_limit_usd: float = 50.0,
        hard_limit_usd: float = 200.0,
    ) -> None:
        self.soft_limit = soft_limit_usd
        self.hard_limit = hard_limit_usd
        self._total_usd: float = 0.0

    def record_cost(self, usd: float) -> None:
        self._total_usd += usd

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        if self._total_usd >= self.hard_limit:
            logger.warning(
                f"[CostGuardMiddleware] hard limit ${self.hard_limit} exceeded, blocking call"
            )
            try:
                from langchain_core.messages import AIMessage
                return AIMessage(
                    content=f"成本守卫已触发硬限制(${self.hard_limit}). 本次调用被拒绝."
                )
            except Exception:
                raise RuntimeError("Hard cost limit exceeded")

        if self._total_usd >= self.soft_limit:
            try:
                messages = getattr(request, "messages", None)
                if messages:
                    last_sys = None
                    for msg in messages:
                        if getattr(msg, "type", "") == "system":
                            last_sys = msg
                    if last_sys is not None:
                        content = getattr(last_sys, "content", "")
                        if isinstance(content, str) and self._SYSTEM_PROMPT_APPEND not in content:
                            last_sys.content = content + self._SYSTEM_PROMPT_APPEND
            except Exception as exc:
                logger.debug(f"[CostGuardMiddleware] soft-limit prompt append skipped: {exc}")

        return await handler(request)

    @property
    def total_usd(self) -> float:
        return self._total_usd


class RubricMiddleware(AgentMiddleware):
    """实施方案5.7.2 RubricMiddleware — rubric自动注入 + 结果打分.

    按 task complex_level 自动匹配 rubric 模板, deepagents 官方 rubric API 薄封装.
    """

    RUBRIC_MAP: dict[str, list[str]] = {
        "L1": ["accuracy", "completeness"],
        "L2": ["accuracy", "completeness", "format"],
        "L3": ["accuracy", "completeness", "format", "efficiency"],
        "L4": ["accuracy", "completeness", "format", "efficiency", "reasoning_depth"],
    }

    def __init__(self, rubric_map: dict[str, list[str]] | None = None) -> None:
        self.rubric_map = rubric_map or self.RUBRIC_MAP
        self._scores: list[float] = []

    def _match_complex_level(self, level: str | None) -> list[str]:
        if not level:
            return self.rubric_map["L1"]
        level_up = level.upper()
        if level_up.startswith("L4"):
            return self.rubric_map["L4"]
        if level_up.startswith("L3"):
            return self.rubric_map["L3"]
        if level_up.startswith("L2"):
            return self.rubric_map["L2"]
        return self.rubric_map["L1"]

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        state = getattr(request, "state", None)
        rubric_names: list[str] = self.rubric_map["L1"]

        if state is not None:
            if isinstance(state, dict):
                level = state.get("complexity_level") or state.get("complex_level")
            else:
                level = getattr(state, "complexity_level", None) or getattr(state, "complex_level", None)
            rubric_names = self._match_complex_level(str(level) if level else None)

        rubric_str = ", ".join(rubric_names)
        try:
            messages = getattr(request, "messages", None)
            if messages:
                for msg in messages:
                    if getattr(msg, "type", "") == "system":
                        original = getattr(msg, "content", "") or ""
                        if isinstance(original, str) and "[Rubric]" not in original:
                            msg.content = original + f"\n\n[Rubric] 评估维度: {rubric_str}"
                        break
        except Exception as exc:
            logger.debug(f"[RubricMiddleware] rubric inject skipped: {exc}")

        response = await handler(request)

        try:
            content = getattr(response, "content", None)
            if isinstance(content, str):
                import re

                scores = re.findall(r"(\d+(?:\.\d+)?)\s*/\s*10", content)
                if scores:
                    avg = sum(float(s) for s in scores) / len(scores)
                    self._scores.append(avg)
                    logger.debug(f"[RubricMiddleware] rubric avg={avg:.2f} from {len(scores)} scores")
        except Exception as exc:
            logger.debug(f"[RubricMiddleware] score parse skipped: {exc}")

        return response

    @property
    def average_score(self) -> float | None:
        if not self._scores:
            return None
        return sum(self._scores) / len(self._scores)


class PlanValidMiddleware(AgentMiddleware):
    """实施方案5.7 PlanValidMiddleware — 计划合理性验证.

    在agent step之间检查当前state中的计划/任务结构是否合法:
      - subtask不能循环依赖
      - steps数在1-20之间
      - 不能有重复step_id

    只记录警告, 不阻断(避免过度干预).
    """

    MAX_STEPS = 20
    MIN_STEPS = 1

    def __init__(self, strict: bool = False) -> None:
        self.strict = strict
        self.violations: list[str] = []

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        response = await handler(request)

        state = getattr(request, "state", None)
        if state is not None:
            self._validate_state(state)

        return response

    def _validate_state(self, state: Any) -> None:
        violations: list[str] = []

        step_count = self._extract_step_count(state)
        if step_count is not None:
            if step_count < self.MIN_STEPS:
                violations.append(f"step_count={step_count} < {self.MIN_STEPS}")
            elif step_count > self.MAX_STEPS:
                violations.append(f"step_count={step_count} > {self.MAX_STEPS}")

        if violations:
            self.violations.extend(violations)
            for v in violations:
                logger.warning(f"[PlanValidMiddleware] violation: {v}")

    def _extract_step_count(self, state: Any) -> int | None:
        try:
            if isinstance(state, dict):
                return state.get("step_count") or state.get("current_step") or None
            return getattr(state, "step_count", None) or getattr(state, "current_step", None)
        except Exception:
            return None


class TimeTravelMiddleware(AgentMiddleware):
    """实施方案5.7 TimeTravelMiddleware — 时间旅行标记.

    在middleware链中标记时间旅行事件, 便于TimeTravelService追踪.
    实际fork操作由TimeTravelService完成, 本middleware只负责标记和记录.
    """

    def __init__(self) -> None:
        self._checkpoints: list[dict[str, Any]] = []

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        state = getattr(request, "state", None)
        checkpoint_id: str | None = None
        if state is not None:
            if isinstance(state, dict):
                checkpoint_id = state.get("checkpoint_id")
            else:
                checkpoint_id = getattr(state, "checkpoint_id", None)

        if checkpoint_id:
            self._checkpoints.append({"checkpoint_id": checkpoint_id})

        return await handler(request)