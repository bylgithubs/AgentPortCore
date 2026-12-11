"""统一评测编排层（L3 横切编排：版本回归 / 容量压测）。

``EvaluationPipeline`` 是评测体系的横切编排入口，仅承载两个不持有评分逻辑的
调度方法：

- ``run_regression``：委托 L4 注入的 ``regression_runner`` hook，做候选版本 vs
  基线对比（默认仅参考，``--block`` 接入 CI 阻塞）；
- ``run_capacity``：委托 L4 注入的 ``capacity_runner`` hook，做 locust 压测
  p95 → ``latency`` 维归一化并发射到 Langfuse。

本模块只持有**编排控制流**，不实现任何具体打分或 IO：所有执行逻辑通过
:class:`PipelineHooks` 依赖注入。因此 ``evaluation`` 包不反向依赖顶层 ``eval``
目录，保持 ``eval → evaluation`` 的单向依赖方向。

门禁主入口（离线 L1/L2/L3 打分 + 阈值决策 + 降级逃生）由
``eval/scripts/run_experiment.py`` 直调各层 gate 承担，不经此 pipeline——门禁
需要细粒度的分层失败收集、SLO 判定与降级逃生，不适合抽象为通用 scorers 流水线；
17 维维度分的统一落库（A1）已由 ``OnlineEvalEngine.evaluate_run`` 在评分执行层
内部完成，无需编排层二次收集。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class PipelineHooks:
    """横切编排的依赖注入容器：仅承载回归 / 容量 runner。"""

    regression_runner: Callable[..., Any] | None = None
    capacity_runner: Callable[..., Any] | None = None


class EvaluationPipeline:
    """横切编排器：回归门禁 / 容量门禁经此统一调度入口。"""

    def __init__(self, hooks: PipelineHooks) -> None:
        self._hooks = hooks

    def run_regression(self, **kwargs: Any) -> Any:
        """横切：回归对比。L4 注入 regression_runner，pipeline 只负责统一调度入口。"""
        runner = self._hooks.regression_runner
        if runner is None:
            raise RuntimeError("pipeline not configured with regression_runner hook")
        return runner(**kwargs)

    def run_capacity(self, **kwargs: Any) -> Any:
        """横切：容量判定与维度分发射。L4 注入 capacity_runner，pipeline 只负责统一调度入口。"""
        runner = self._hooks.capacity_runner
        if runner is None:
            raise RuntimeError("pipeline not configured with capacity_runner hook")
        return runner(**kwargs)


__all__ = ["EvaluationPipeline", "PipelineHooks"]