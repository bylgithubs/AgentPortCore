from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_log = logging.getLogger(__name__)

# 进程内保留的 run 级 token budget 上限，对齐 MetricsCollector.MAX_IN_MEMORY_RUN_METRICS
# 与 OTelTracer.MAX_IN_MEMORY_TRACES；每个触发工具调用的 run 都会懒加载创建一个 budget，
# 而 release() 并非主路径必调，超出后按插入顺序淘汰最旧记录，避免长期运行 _budgets
# 只增不减导致内存泄漏。容量足够大，刚结束 run 的 budget 在评测取数完成前不会被误淘汰。
MAX_IN_MEMORY_BUDGETS = 2000


def _estimate_tokens(text: str) -> int:
    """粗估 token 数：中文 1 字 ≈ 1.5 token，英文 4 字符 ≈ 1 token。"""
    if not text:
        return 0
    char_count = len(text)
    cjk_count = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    ascii_count = char_count - cjk_count
    return int(cjk_count * 1.5 + ascii_count / 4)


@dataclass
class TokenBudget:
    total: int
    used: int = 0
    category_used: dict[str, int] = field(default_factory=dict)
    category_ratios: dict[str, float] = field(
        default_factory=lambda: {
            "llm_call": 0.7,
            "knowledge_retrieve": 0.15,
            "mcp_tool": 0.15,
        }
    )

    def category_budget(self, category: str) -> int:
        ratio = self.category_ratios.get(category, 0.1)
        return max(0, int(self.total * ratio) - self.category_used.get(category, 0))

    @property
    def remaining(self) -> int:
        return max(0, self.total - self.used)

    def consume(self, category: str, amount: int) -> int:
        allowed = min(amount, self.remaining, self.category_budget(category))
        self.used += allowed
        self.category_used[category] = self.category_used.get(category, 0) + allowed
        return allowed

    def is_exhausted(self) -> bool:
        return self.used >= self.total

    def would_exceed(self, category: str, amount: int) -> bool:
        return amount > self.remaining or amount > self.category_budget(category)


class TokenGovernor:
    def __init__(self, default_budget: int = 100000):
        self._budgets: dict[str, TokenBudget] = {}
        self._default_budget = default_budget

    @property
    def default_budget(self) -> int:
        return self._default_budget

    def create_budget(
        self, run_id: str, total: int | None = None, category_ratios: dict[str, float] | None = None
    ) -> TokenBudget:
        budget = TokenBudget(
            total=total or self._default_budget,
            category_ratios=category_ratios or TokenBudget(total=1).category_ratios,
        )
        self._budgets[run_id] = budget
        self._evict_old_budgets()
        return budget

    def _evict_old_budgets(self) -> None:
        # 按插入顺序（dict 保序）淘汰最旧记录，对齐 MetricsCollector._evict_old_run_metrics。
        while len(self._budgets) > MAX_IN_MEMORY_BUDGETS:
            oldest = next(iter(self._budgets))
            self._budgets.pop(oldest, None)

    def get_budget(self, run_id: str) -> TokenBudget | None:
        return self._budgets.get(run_id)

    async def check_and_consume(self, run_id: str, category: str, estimated_tokens: int) -> tuple[bool, int]:
        budget = self._budgets.get(run_id)
        if budget is None:
            budget = self.create_budget(run_id)

        if budget.would_exceed(category, estimated_tokens):
            _log.warning(
                "TokenGovernor REJECT run=%s cat=%s need=%d remaining=%d cat_budget=%d",
                run_id,
                category,
                estimated_tokens,
                budget.remaining,
                budget.category_budget(category),
            )
            return False, 0

        actual = budget.consume(category, estimated_tokens)
        return True, actual

    async def stream_checked(self, run_id: str, category: str, token_iter: AsyncIterator[str]) -> AsyncIterator[str]:
        budget = self._budgets.get(run_id)
        if budget is None:
            budget = self.create_budget(run_id)

        async for chunk in token_iter:
            chunk_tokens = max(1, len(chunk) // 4)
            if budget.would_exceed(category, chunk_tokens):
                _log.warning("TokenGovernor stream cut run=%s cat=%s", run_id, category)
                break
            budget.consume(category, chunk_tokens)
            yield chunk

    def release(self, run_id: str) -> TokenBudget | None:
        return self._budgets.pop(run_id, None)

    def estimate_tool_call_tokens(self, tool_name: str, args: dict[str, Any]) -> int:
        """估算工具调用输入的 token 数。

        将参数序列化为 JSON 后估算 token，用于工具调用前的预算预检查。
        """
        import json

        try:
            serialized = json.dumps(args, ensure_ascii=False, default=str)
        except Exception:
            serialized = str(args)
        return _estimate_tokens(serialized)

    async def check_tool_call(
        self,
        run_id: str,
        tool_name: str,
        args: dict[str, Any],
        *,
        category: str = "mcp_tool",
        estimated_output_tokens: int = 500,
    ) -> tuple[bool, int]:
        """工具调用前的 token 预算预检查。

        估算输入 token + 预估输出 token，检查是否超出预算。
        返回 (allowed, estimated_total_tokens)。
        """
        input_tokens = self.estimate_tool_call_tokens(tool_name, args)
        total_estimate = input_tokens + estimated_output_tokens

        budget = self._budgets.get(run_id)
        if budget is None:
            budget = self.create_budget(run_id)

        if budget.would_exceed(category, total_estimate):
            _log.warning(
                "TokenGovernor tool REJECT run=%s tool=%s need=%d (in=%d out=%d) remaining=%d",
                run_id,
                tool_name,
                total_estimate,
                input_tokens,
                estimated_output_tokens,
                budget.remaining,
            )
            return False, total_estimate

        return True, total_estimate

    async def consume_tool_result(
        self,
        run_id: str,
        tool_name: str,
        result_text: str,
        *,
        category: str = "mcp_tool",
        input_tokens: int = 0,
    ) -> int:
        """工具调用完成后，根据实际输出消耗 token 预算。

        返回实际消耗的 token 数。
        """
        output_tokens = _estimate_tokens(result_text)
        total = input_tokens + output_tokens

        budget = self._budgets.get(run_id)
        if budget is None:
            budget = self.create_budget(run_id)

        actual = budget.consume(category, total)
        _log.debug(
            "TokenGovernor tool consume run=%s tool=%s in=%d out=%d actual=%d remaining=%d",
            run_id,
            tool_name,
            input_tokens,
            output_tokens,
            actual,
            budget.remaining,
        )
        return actual


token_governor = TokenGovernor()