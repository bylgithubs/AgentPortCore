from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TokenBudget:
    run_id: str
    limit: int
    used: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    is_exhausted: bool = False
    model_breakdown: dict[str, dict[str, int]] = field(default_factory=dict)

    def remaining(self) -> int:
        return max(self.limit - self.used, 0)

    def consume(self, input_tokens: int, output_tokens: int, from_cache: bool = False) -> bool:
        if self.is_exhausted:
            return False
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.used += input_tokens + output_tokens
        if from_cache:
            self.cache_hits += 1
        else:
            self.cache_misses += 1
        if self.used >= self.limit:
            self.is_exhausted = True

        from agentportcore.engine.infrastructure.observability.metrics_alert import check_token_budget_alert

        check_token_budget_alert(self.used, self.limit, run_id=self.run_id)

        return not self.is_exhausted


@dataclass
class CostReport:
    run_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    model_breakdown: dict[str, dict[str, int]] = field(default_factory=dict)


class TokenBudgetManager:
    _instance: TokenBudgetManager | None = None

    MODEL_COSTS: dict[str, float] = {
        "gpt-4o": 0.005,
        "gpt-4o-mini": 0.00015,
        "gpt-4-turbo": 0.01,
        "o1": 0.015,
        "o1-mini": 0.003,
        "o3": 0.015,
        "o3-mini": 0.003,
    }

    def __new__(cls) -> TokenBudgetManager:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._budgets: dict[str, TokenBudget] = {}

    def set_budget(self, run_id: str, limit: int) -> TokenBudget:
        self._budgets[run_id] = TokenBudget(run_id=run_id, limit=limit)
        return self._budgets[run_id]

    def get_budget(self, run_id: str) -> TokenBudget | None:
        return self._budgets.get(run_id)

    def record_usage(
        self,
        run_id: str,
        input_tokens: int,
        output_tokens: int,
        model: str = "",
    ) -> bool:
        budget = self._budgets.get(run_id)
        if budget is None:
            self._budgets[run_id] = TokenBudget(run_id=run_id, limit=max(input_tokens + output_tokens, 100000))
            budget = self._budgets[run_id]

        ok = budget.consume(input_tokens, output_tokens)
        if model:
            breakdown = budget.model_breakdown.setdefault(model, {"input": 0, "output": 0, "total": 0})
            breakdown["input"] += input_tokens
            breakdown["output"] += output_tokens
            breakdown["total"] += input_tokens + output_tokens
        return ok

    def estimate_cost(self, run_id: str) -> CostReport:
        budget = self._budgets.get(run_id)
        if budget is None:
            return CostReport(run_id=run_id)
        report = CostReport(
            run_id=run_id,
            input_tokens=budget.input_tokens,
            output_tokens=budget.output_tokens,
            total_tokens=budget.input_tokens + budget.output_tokens,
        )
        for model, usage in budget.model_breakdown.items():
            rate = self.MODEL_COSTS.get(model, 0.001)
            report.estimated_cost_usd += (usage["input"] + usage["output"]) / 1000 * rate
        return report

    def get_total_usage(self) -> dict[str, int]:
        total_input = sum(b.input_tokens for b in self._budgets.values())
        total_output = sum(b.output_tokens for b in self._budgets.values())
        return {"input": total_input, "output": total_output, "total": total_input + total_output}


token_budget_manager = TokenBudgetManager()


class SemanticCache:
    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}

    def get(self, cache_key: str) -> Any | None:
        return self._cache.get(cache_key)

    def put(self, cache_key: str, value: Any) -> None:
        self._cache[cache_key] = value

    def clear(self) -> None:
        self._cache.clear()


semantic_cache = SemanticCache()
