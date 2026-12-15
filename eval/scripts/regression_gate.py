"""版本回归对比守门 CLI（实施方案 §5.3 / §6 Phase 3）。

对比候选评测报告与基线报告，判定候选版本相对基线的退化（总分 / pass 翻转 /
维度分下降）。默认仅输出参考结论、不阻塞（对齐 §7 风险 #1 回退约定：离线
报告并排对比不替代官方 ArenaGEval pairwise 裁决）；``--block`` 时存在退化则
退出码非 0，可接入 CI。

用法：
  uv run python eval/scripts/regression_gate.py                       # baseline=最新快照, candidate=latest
  uv run python eval/scripts/regression_gate.py --baseline <path> --candidate <path>
  uv run python eval/scripts/regression_gate.py --block --total-threshold 0.02 --dim-threshold 0.05
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from agentportcore.evaluation.metrics.regression import (
    compare_reports,
    fetch_langfuse_baseline_report,
)
from agentportcore.evaluation.pipeline import EvaluationPipeline, PipelineHooks

from eval import EVAL_ROOT

REPORTS_DIR = os.path.join(EVAL_ROOT, "reports")
SNAPSHOT_DIR = os.path.join(REPORTS_DIR, "snapshots")
LATEST_PATH = os.path.join(REPORTS_DIR, "latest.json")


def _load(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _regression_total_threshold() -> float:
    """从 gate_config.regression.total_threshold 读取 baseline overall_pass 判定下限；缺失回落 0.7。"""
    try:
        from eval.scripts.run_experiment import CONFIG_PATH, load_config

        cfg = load_config(CONFIG_PATH)
        val = (cfg.get("regression") or {}).get("total_threshold")
        if val is None:
            return 0.7
        return float(val)
    except Exception:  # noqa: BLE001
        return 0.7


def _latest_snapshot(exclude: str | None = None) -> str | None:
    files = sorted(glob.glob(os.path.join(SNAPSHOT_DIR, "report-*.json")))
    if exclude:
        exclude_abs = os.path.abspath(exclude)
        files = [f for f in files if os.path.abspath(f) != exclude_abs]
    return files[-1] if files else None


def _resolve(path: str, *, is_baseline: bool, candidate_path: str | None) -> str:
    if path == "auto":
        if not is_baseline:
            return LATEST_PATH
        snap = _latest_snapshot(exclude=candidate_path)
        if snap is None:
            print(f"[regression] no baseline snapshot found in {SNAPSHOT_DIR}; use --baseline-source=langfuse or --baseline <path>", file=sys.stderr)
            sys.exit(2)
        return snap
    if path == "latest":
        return LATEST_PATH
    return path


def _resolve_baseline_report(args, candidate_path: str) -> tuple[dict[str, Any], str]:
    """解析基线报告：指定了 --baseline 路径或 source=local 时走本地文件；
    source=auto/langfuse 时优先从 Langfuse 数据平面拉取，无数据则回退本地快照。
    """
    if args.baseline_source == "local" or args.baseline != "auto":
        path = _resolve(args.baseline, is_baseline=True, candidate_path=candidate_path)
        return _load(path), os.path.basename(path)

    report = fetch_langfuse_baseline_report(total_threshold=_regression_total_threshold())
    if report is not None:
        authority = report.get("data_source", {}).get("authority", "langfuse")
        return report, f"langfuse({authority})"

    if args.baseline_source == "langfuse":
        print(
            "[regression] --baseline-source=langfuse but Langfuse returned no baseline data",
            file=sys.stderr,
        )
        sys.exit(3)

    snap = _latest_snapshot(exclude=candidate_path)
    if snap is None:
        print(
            f"[regression] no baseline available: Langfuse empty and no snapshot in {SNAPSHOT_DIR}",
            file=sys.stderr,
        )
        sys.exit(2)
    print(f"[regression] Langfuse baseline unavailable; falling back to local snapshot: {snap}")
    return _load(snap), os.path.basename(snap) + " (langfuse-empty fallback)"


def _print(result) -> None:
    print("=" * 64)
    print("  Regression Gate")
    print("=" * 64)
    print(f"  baseline : {result.baseline_label}  total={result.baseline_total:.4f}  pass={'ok' if not result.overall_pass_flip_to_fail else 'FAIL'}")
    print(f"  candidate: {result.candidate_label}  total={result.candidate_total:.4f}  delta={result.total_delta:+.4f}")
    print("-" * 64)
    if result.level_deltas:
        print("  level deltas:")
        for lvl in sorted(result.level_deltas):
            print(f"    {lvl:4s}: {result.level_deltas[lvl]:+.4f}")
    if result.regressed_dimensions:
        print(f"  regressed dimensions: {result.regressed_dimensions}")
    if result.failed_count_deltas and any(v != 0 for v in result.failed_count_deltas.values()):
        print("  failed-count deltas:")
        for lvl in sorted(result.failed_count_deltas):
            if result.failed_count_deltas[lvl]:
                print(f"    {lvl:4s}: {result.failed_count_deltas[lvl]:+d}")
    print("-" * 64)
    if result.has_regression:
        print("  REGRESSION DETECTED:")
        for reason in result.reasons:
            print(f"    - {reason}")
    else:
        print("  no regression detected")
    print(f"  blocking = {result.blocking}")
    print("=" * 64)


def _regression_runner(
    *,
    baseline,
    candidate,
    baseline_label,
    candidate_label,
    total_threshold,
    dim_threshold,
    block_on_regression,
):
    return compare_reports(
        baseline,
        candidate,
        baseline_label=baseline_label,
        candidate_label=candidate_label,
        total_threshold=total_threshold,
        dim_threshold=dim_threshold,
        block_on_regression=block_on_regression,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare candidate eval report against baseline")
    parser.add_argument("--baseline", default="auto", help="baseline report path | 'auto' (latest snapshot)")
    parser.add_argument(
        "--baseline-source",
        choices=("auto", "langfuse", "local"),
        default="auto",
        help="baseline origin: auto=prefer Langfuse then local snapshot; langfuse=force Langfuse; local=force local (default: auto)",
    )
    parser.add_argument("--candidate", default="latest", help="candidate report path | 'latest' (default)")
    parser.add_argument("--total-threshold", type=float, default=0.0, help="total score regression threshold (default 0.0)")
    parser.add_argument("--dim-threshold", type=float, default=0.0, help="per-dimension regression threshold (default 0.0)")
    parser.add_argument("--block", action="store_true", help="exit non-zero when regression detected (default: reference only)")
    parser.add_argument("--label-baseline", default=None)
    parser.add_argument("--label-candidate", default=None)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)
    pipeline = EvaluationPipeline(hooks=PipelineHooks(regression_runner=_regression_runner))

    candidate_path = _resolve(args.candidate, is_baseline=False, candidate_path=None)
    baseline, baseline_label = _resolve_baseline_report(args, candidate_path)
    candidate = _load(candidate_path)
    result = pipeline.run_regression(
        baseline=baseline,
        candidate=candidate,
        baseline_label=args.label_baseline or baseline_label,
        candidate_label=args.label_candidate or os.path.basename(candidate_path),
        total_threshold=args.total_threshold,
        dim_threshold=args.dim_threshold,
        block_on_regression=args.block,
    )

    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print(result)

    return 1 if result.blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())