"""统一评测编排层（实施方案 §6 四层架构 · L3 编排层）。

``EvaluationPipeline`` 是评测体系的单一编排入口，负责：

1. 按请求层级顺序调度各层打分执行器（L1 / L2 / L3）；
2. 调用聚合器产出 ``EvalReport``；
3. 收集 14 维评分、写入数据平面（latest.json + 快照）；
4. 触发生产漂移闭环（best-effort）。

本模块只持有**编排控制流**，不实现任何具体打分或 IO：所有执行逻辑通过
:class:`PipelineHooks` 依赖注入。因此 ``evaluation`` 包不反向依赖顶层 ``eval``
目录，保持 ``eval → evaluation`` 的单向依赖方向。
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
    """编排器依赖注入容器：所有"做什么"由调用方提供，pipeline 只负责"何时做"。"""

    scorers: dict[str, Scorer]
    build_report: ReportBuilder
    collect_dimensions: DimensionCollector
    write_report: ReportWriter
    save_snapshot: SnapshotSaver
    is_full_run: FullRunPredicate
    print_summary: SummaryPrinter
    drift_check: DriftChecker
    log_prefix: str = "pipeline"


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

        try:
            drifted = hooks.drift_check()
            if drifted:
                print(f"[{hooks.log_prefix}] drift detected on {len(drifted)} dimension(s):")
                for slug, info in drifted.items():
                    print(
                        f"    - {slug}: direction={info['direction']} "
                        f"|z|={info['z_score']:.2f} baseline={info['baseline_mean']:.3f} "
                        f"current={info['current_mean']:.3f}"
                    )
            else:
                print(f"[{hooks.log_prefix}] no significant drift detected")
        except Exception as exc:  # noqa: BLE001
            print(f"[{hooks.log_prefix}] drift check skipped (best-effort): {exc}")

        return report


__all__ = ["EvaluationPipeline", "PipelineHooks"]