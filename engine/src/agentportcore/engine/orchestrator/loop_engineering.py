"""Loop Engineering — 四循环 PG 配置化 (实施方案 5.6).

四循环:
  1. Clarification loop  — 模糊需求澄清 (ambiguous → clear)
  2. Verification loop   — 结果评分 + rubric 验证 (score < threshold → replan)
  3. Reflect loop        — 反思 + 渐进式优化 + 震荡检测
  4. Cost Control loop   — Token/成本预算软/硬限流

所有阈值从 PG unified_runtime_config 读取:
  runtime.loops_verification_rubric
  runtime.loops_reflect_backoff
  runtime.loops_cost_budget_soft_limit
  runtime.loops_oscillation_threshold
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class LoopEngineer:
    """LoopEngineer — 四循环配置加载与决策."""

    DEFAULT_CONFIG = {
        "verification_score_threshold": 7.0,
        "verification_max_retries": 3,
        "reflect_max_iterations": 5,
        "reflect_backoff_steps": [0, 1, 2, 4, 8],
        "cost_soft_limit_usd": 50.0,
        "cost_hard_limit_usd": 200.0,
        "max_cost_per_complexity_tier": {"L1": 1.0, "L2": 3.0, "L3": 10.0, "L4": 30.0},
        "simple_task_cheap_model_min_score": 0.7,
        "oscillation_score_improvement_min": 1.0,
        "oscillation_window": 3,
        "oscillation_max_same_stage_replans": 3,
    }

    def __init__(self, config_loader: Any | None = None) -> None:
        self.config_loader = config_loader
        self._config: dict[str, Any] = {}

    async def load(self) -> dict[str, Any]:
        if self._config:
            return self._config
        cfg = dict(self.DEFAULT_CONFIG)
        if self.config_loader is not None:
            try:
                all_cfg = await self.config_loader.load_all()
                loops = all_cfg.get("runtime", {}).get("loops", {})
                if loops:
                    for k, v in loops.items():
                        if k in cfg:
                            cfg[k] = v
            except Exception as exc:
                logger.debug(f"[LoopEngineer] config load failed: {exc}")
        self._config = cfg
        return cfg

    def get(self, key: str, default: Any = None) -> Any:
        return self._config.get(key, default if default is not None else self.DEFAULT_CONFIG.get(key))

    def should_verify(self, score: float) -> bool:
        threshold = self.get("verification_score_threshold", 7.0)
        return score < float(threshold)

    def should_replan(self, iteration: int) -> bool:
        max_iter = self.get("reflect_max_iterations", 5)
        return iteration < int(max_iter)

    def get_backoff_seconds(self, iteration: int) -> int:
        steps = self.get("reflect_backoff_steps", [0, 1, 2, 4, 8])
        idx = min(iteration, len(steps) - 1)
        return int(steps[idx])

    def check_cost(self, current_cost: float) -> str:
        soft = float(self.get("cost_soft_limit_usd", 50.0))
        hard = float(self.get("cost_hard_limit_usd", 200.0))
        if current_cost >= hard:
            return "HARD_BLOCK"
        if current_cost >= soft:
            return "SOFT_WARN"
        return "OK"

    def check_cost_by_complexity(self, current_cost: float, complexity_level: str) -> str:
        tier_limits = self.get("max_cost_per_complexity_tier", {"L1": 1.0, "L2": 3.0, "L3": 10.0, "L4": 30.0})
        level = (complexity_level or "L1").upper()
        limit = float(tier_limits.get(level, tier_limits.get("L1", 1.0)))
        if current_cost >= limit:
            return "TIER_BLOCK"
        if current_cost >= limit * 0.8:
            return "TIER_WARN"
        return "OK"

    def detect_oscillation(self, score_history: list[float], plan_hashes: list[str], stage_replan_counts: dict[str, int]) -> dict[str, Any]:
        min_improvement = float(self.get("oscillation_score_improvement_min", 1.0))
        window = int(self.get("oscillation_window", 3))
        max_same_stage = int(self.get("oscillation_max_same_stage_replans", 3))

        result = {"oscillating": False, "reason": None}

        if len(score_history) >= window:
            recent = score_history[-window:]
            if len(recent) >= 2:
                improvement = recent[-1] - recent[0]
                if improvement < min_improvement:
                    result["oscillating"] = True
                    result["reason"] = f"score no improvement: {recent}, delta={improvement:.2f} < {min_improvement}"
                    return result

        if len(plan_hashes) >= 4:
            recent_hashes = plan_hashes[-4:]
            if len(set(recent_hashes)) < len(recent_hashes):
                result["oscillating"] = True
                result["reason"] = f"plan reversed: {recent_hashes}"
                return result

        for stage, count in stage_replan_counts.items():
            if count >= max_same_stage:
                result["oscillating"] = True
                result["reason"] = f"stage '{stage}' replanned {count} times >= {max_same_stage}"
                return result

        return result