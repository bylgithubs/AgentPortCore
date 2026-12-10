"""统一评测编排层（实施方案 §6 四层架构 · L3 编排层）。

``EvaluationPipeline`` 是评测体系的单一编排入口，负责：

1. 按请求层级顺序调度各层打分执行器（L1 / L2 / L3）；
2. 调用聚合器产出 ``EvalReport``；
3. 收集 17 维评分、写入数据平面（latest.json + 快照）；
4. 触发生产漂移闭环（best-effort）。

本模块只持有**编排控制流**，不实现任何具体打分或 IO：所有执行逻辑通过
:class:`PipelineHooks` 依赖注入。因此 ``evaluation`` 包不反向依赖顶层 ``eval``
目录，保持 ``eval → evaluation`` 的单向依赖方向。

横切作业（回归门禁 / 容量门禁）同样经此入口调度：L4 门禁层注入
``regression_runner`` / ``capacity_runner`` hook，再调用 ``run_regression`` /
``run_capacity``，不直接 import L2 算分函数（实施方案 §3.2 L4 职责约定）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from agentportcore.evaluation.report import EvalReport, SampleResult

Scorer = Callable[[], list[SampleResult]]
ReportBuilder = Callable[[dict[str, list[SampleResult]]], EvalReport]
DimensionCollector = Callable[[], list]
DriftChecker = Callable[[], dict[str, dict]]
SnapshotSaver = Callable[[EvalReport], str | None]
SummaryPrinter = Callable[[EvalReport], None]
ReportWriter = Callable[[EvalReport, str | None], str]
FullRunPredicate = Callable[[list[str]], bool]


@dataclass
class PipelineHooks:
    """编排器依赖注入容器：所有"做什么"由调用方提供，pipeline 只负责"何时做"。

    两种构造模式：
    - 全量模式（``run``）：注入前 8 个字段，由 ``eval/runner.py`` 装配；
    - 横切模式（``run_regression`` / ``run_capacity``）：仅注入对应 runner，
      前 8 个字段留 None（不被访问）。
    """

    scorers: dict[str, Scorer] | None = None
    build_report: ReportBuilder | None = None
    collect_dimensions: DimensionCollector | None = None
    write_report: ReportWriter | None = None
    save_snapshot: SnapshotSaver | None = None
    is_full_run: FullRunPredicate | None = None
    print_summary: SummaryPrinter | None = None
    drift_check: DriftChecker | None = None
    log_prefix: str = "pipeline"
    regression_runner: Callable[..., Any] | None = None
    capacity_runner: Callable[..., Any] | None = None


class EvaluationPipeline:
    """统一编排器：所有评测入口（CLI / CI / 回归门禁 / 容量门禁）都应经此调度。"""

    def __init__(self, hooks: PipelineHooks) -> None:
        self._hooks = hooks

    def run(self, levels: list[str], report_path: str | None = None) -> EvalReport:
        hooks = self._hooks
        level_results: dict[str, list[SampleResult]] = {}
        for lvl in levels:
            scorer = hooks.scorers.get(lvl)
            if scorer is not None:
                level_results[lvl] = scorer()

        report = hooks.build_report(level_results)
        report.dimensions = hooks.collect_dimensions()

        drifted: dict[str, dict] = {}
        drift_error: str | None = None
        try:
            drifted = hooks.drift_check() or {}
        except Exception as exc:  # noqa: BLE001
            drift_error = str(exc)
        report.drift = drifted

        out_path = hooks.write_report(report, report_path)
        snap_path: str | None = None
        if report_path is None and hooks.is_full_run(levels):
            snap_path = hooks.save_snapshot(report)

        hooks.print_summary(report)
        if report.dimensions:
            print(f"[{hooks.log_prefix}] dimension scores: {len(report.dimensions)} dimensions (LLM judge)")
        print(f"[{hooks.log_prefix}] report saved -> {out_path}")
        if snap_path:
            print(f"[{hooks.log_prefix}] baseline snapshot saved -> {snap_path}")

        if drift_error is not None:
            print(f"[{hooks.log_prefix}] drift check skipped (best-effort): {drift_error}")
        elif drifted:
            print(f"[{hooks.log_prefix}] drift detected on {len(drifted)} dimension(s):")
            for slug, info in drifted.items():
                print(
                    f"    - {slug}: direction={info['direction']} "
                    f"|z|={info['z_score']:.2f} baseline={info['baseline_mean']:.3f} "
                    f"current={info['current_mean']:.3f}"
                )
        else:
            print(f"[{hooks.log_prefix}] no significant drift detected")

        return report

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