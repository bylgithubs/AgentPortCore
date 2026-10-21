from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_log = logging.getLogger(__name__)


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

    def create_budget(
        self, run_id: str, total: int | None = None, category_ratios: dict[str, float] | None = None
    ) -> TokenBudget:
        budget = TokenBudget(
            total=total or self._default_budget,
            category_ratios=category_ratios or TokenBudget(total=1).category_ratios,
        )
        self._budgets[run_id] = budget
        return budget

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
