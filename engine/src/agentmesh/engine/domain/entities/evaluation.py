from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0

    def merge(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
            estimated_cost_usd=self.estimated_cost_usd + other.estimated_cost_usd,
        )


@dataclass
class DatasetEvalResult:
    run_id: str
    metrics: dict[str, float] = field(default_factory=dict)
    pass_fail: bool = False
    grader_feedback: str | None = None
    latency_ms: float = 0.0
    token_usage: TokenUsage = field(default_factory=TokenUsage)


@dataclass
class EvalDataset:
    id: str
    name: str
    version: str
    input_cases: list[dict] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
