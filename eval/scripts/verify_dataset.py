"""评测集终态验收校验脚本。

校验项（对齐实施方案终态验收）：
  1. 样本数量下限：L1 >= 90、L2 >= 400、L3 >= 58
  2. 项目评估维度覆盖：跨三层全部样本，十二大维度（12 维）每维度 >= 5 条，覆盖率 >= 0.95
  3. L1 可复现：固定输入下连续两次运行 L1，得分与通过计数方差 = 0
  4. L1 性能：单次运行 <= 60s
  5. 默认模式全绿：overall_pass = True 且 total_score >= 0.7

退出码 0 表示全部通过，非 0 表示存在未达标项（CI 门禁用）。
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from eval import EVAL_ROOT
from eval.agreement import KAPPA_THRESHOLD, l3_reviewer_agreement
from eval.loader import LEVELS, count_by_level, load_samples
from eval.project_metrics import PROJECT_METRIC_NAMES, PROJECT_METRIC_SLUGS, coverage, dimensions_of_tags

# 报告视图分层聚合权重：取自 dimensions.py 单一事实来源（L1×0.3 + L2×0.4 + L3×0.3），
# 与 ``OnlineEvalEngine`` 在线聚合的 ``total_score`` 口径保持一致；主门禁 gate_config.weights
# （0.40/0.35/0.25）是另一套实验级聚合，二者数值不同为有意设计（见 ``run_experiment.py`` 加权阻断逻辑，读 gate_config.weights / thresholds.overall）。
# 不再保留本地第三套权重常量，避免与 SSoT 口径漂移（X-7 约束）。
from agentportcore.evaluation.dimensions import LAYER_WEIGHTS

MIN_COUNTS = {"l1": 90, "l2": 400, "l3": 58}
MIN_PER_DIMENSION = 5
MIN_COVERAGE = 0.95
L1_TIME_BUDGET = 60.0
# 终态验收「默认全绿」门槛（数据集质量验收）：默认模式（离线确定性 gate，无 LLM gateway）
# 下数据集应产出全绿报告。该门槛独立于主门禁 gate_config.thresholds.overall(=0.75) ——
# 后者是生产门禁加权总分下限，本脚本只做数据集质量验收，门槛更宽松（0.7）。
MIN_TOTAL_SCORE = 0.7
MIN_L2_REAL_RATIO = 0.60
L2_REAL_SOURCES = ("source:production", "source:memory")


def _check_counts() -> tuple[bool, dict[str, int]]:
    counts = count_by_level()
    ok = True
    print("[verify] sample counts:")
    for lvl in LEVELS:
        n = counts.get(lvl, 0)
        need = MIN_COUNTS[lvl]
        status = "OK" if n >= need else "FAIL"
        if n < need:
            ok = False
        print(f"  {lvl.upper()}: {n} (need >= {need}) -> {status}")
    return ok, counts


def _check_coverage() -> tuple[bool, dict[str, int]]:
    all_samples: list = []
    for lvl in LEVELS:
        all_samples.extend(load_samples(level=lvl))
    counts: dict[str, int] = {}
    for s in all_samples:
        for slug in dimensions_of_tags(s.tags):
            counts[slug] = counts.get(slug, 0) + 1
    cov = coverage(counts, min_per_dimension=MIN_PER_DIMENSION)
    per_dim = cov["per_dimension"]
    meeting = cov["dimensions_meeting_min"]
    ratio = cov["coverage_ratio"]
    print(f"[verify] dimension coverage (min >= {MIN_PER_DIMENSION} per dimension):")
    for slug in PROJECT_METRIC_SLUGS:
        n = per_dim.get(slug, 0)
        name = PROJECT_METRIC_NAMES.get(slug, slug)
        tag = "OK" if n >= MIN_PER_DIMENSION else "LOW"
        print(f"  {slug:22s} ({name}): {n:5d} -> {tag}")
    print(f"  meeting_min: {meeting}/{len(PROJECT_METRIC_SLUGS)}  coverage_ratio={ratio:.4f} (need >= {MIN_COVERAGE})")
    ok = ratio >= MIN_COVERAGE
    if not ok:
        print(f"  FAIL: coverage {ratio:.4f} < {MIN_COVERAGE}")
    return ok, counts


def _check_l2_real_ratio() -> tuple[bool, float]:
    samples = load_samples(level="l2")
    total = len(samples)
    real = 0
    for s in samples:
        if any(t in L2_REAL_SOURCES for t in s.tags):
            real += 1
    ratio = round(real / total, 4) if total else 0.0
    print(
        f"[verify] L2 real-sample ratio (production+memory): {real}/{total} = {ratio:.4f} (need >= {MIN_L2_REAL_RATIO})"
    )
    ok = ratio >= MIN_L2_REAL_RATIO
    if not ok:
        print(f"  FAIL: L2 real ratio {ratio:.4f} < {MIN_L2_REAL_RATIO}")
    return ok, ratio


def _to_item(sample: Any) -> dict[str, Any]:
    return {
        "sample_id": sample.sample_id,
        "level": sample.level,
        "tags": list(sample.tags or []),
        "query": sample.query,
        "expected": sample.expected,
        "expected_output": sample.expected,
        "threshold": sample.threshold,
        "metadata": {
            **dict(sample.metadata or {}),
            "sample_id": sample.sample_id,
            "level": sample.level,
            "tags": list(sample.tags or []),
            "threshold": sample.threshold,
        },
    }


def _summarize(level: str, results: list[dict[str, Any]]) -> tuple[float, dict[str, int]]:
    """scored = passed|failed，skipped 不计入均分（与 ``OnlineEvalEngine`` 在线计分口径一致）。"""
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    scored_scores: list[float] = []
    for r in results:
        passed = bool(r.get("passed"))
        if level == "l1":
            details = r.get("details") or {}
            status = "skipped" if not details.get("subchecks") else ("passed" if passed else "failed")
        else:
            status = "passed" if passed else "failed"
        counts[status] = counts.get(status, 0) + 1
        if status in ("passed", "failed"):
            scored_scores.append(float(r.get("score", 0.0)))
    score = round(sum(scored_scores) / len(scored_scores), 4) if scored_scores else 1.0
    return score, counts


def _build_offline_report(levels: list[str]) -> dict[str, Any]:
    """离线运行指定层，产出与 ``OnlineEvalEngine`` 同口径的报告（level_scores / counts / total_score / overall_pass）。

    直接复用各层单一事实来源的离线 gate（eval.l1_gate / eval.l2_judge / eval.l3_gate），
    不再经由已删除的 eval.runner 旧三层运行器。
    """
    from eval.l1_gate import run_l1_gate_offline
    from eval.l2_judge import run_l2_gate_offline
    from eval.l3_gate import run_l3_gate_offline

    runners = {"l1": run_l1_gate_offline, "l2": run_l2_gate_offline, "l3": run_l3_gate_offline}
    level_scores: dict[str, float] = {}
    counts: dict[str, dict[str, int]] = {}
    total_failed = 0
    for level in levels:
        samples = [_to_item(s) for s in load_samples(level=level)]
        res = runners[level](samples)
        score, cnt = _summarize(level, res.get("results", []))
        level_scores[level] = score
        counts[level] = cnt
        total_failed += cnt.get("failed", 0)
    weights = {lvl: LAYER_WEIGHTS[lvl] for lvl in levels}
    wsum = sum(weights.values())
    total_score = round(sum(level_scores[l] * weights[l] for l in levels) / wsum, 4) if wsum else 0.0
    overall_pass = total_score >= MIN_TOTAL_SCORE and total_failed == 0
    return {"level_scores": level_scores, "counts": counts, "total_score": total_score, "overall_pass": overall_pass}


def _check_reproducibility() -> tuple[bool, float]:
    print("[verify] L1 reproducibility: running twice with fixed input...")
    t0 = time.time()
    r1 = _build_offline_report(["l1"])
    r2 = _build_offline_report(["l1"])
    elapsed = time.time() - t0
    s1 = r1.get("level_scores", {}).get("l1", 0.0)
    s2 = r2.get("level_scores", {}).get("l1", 0.0)
    c1 = r1.get("counts", {}).get("l1", {})
    c2 = r2.get("counts", {}).get("l1", {})
    score_same = s1 == s2
    counts_same = c1 == c2
    variance_ok = score_same and counts_same
    print(f"  run1: score={s1:.4f} counts={c1}")
    print(f"  run2: score={s2:.4f} counts={c2}")
    print(f"  score identical: {score_same}  counts identical: {counts_same}  elapsed={elapsed:.2f}s")
    if elapsed > L1_TIME_BUDGET:
        print(f"  FAIL: L1 run time {elapsed:.2f}s > {L1_TIME_BUDGET}s budget")
    time_ok = elapsed <= L1_TIME_BUDGET
    ok = variance_ok and time_ok
    if not variance_ok:
        print("  FAIL: L1 is not deterministic (variance != 0)")
    return ok, elapsed


def _check_default_green() -> tuple[bool, float]:
    print("[verify] default-mode full run (offline gates, no platform / no LLM gateway)...")
    report = _build_offline_report(["l1", "l2", "l3"])
    total = report.get("total_score", 0.0)
    overall = bool(report.get("overall_pass", False))
    print(f"  total_score={total:.4f} overall_pass={overall} (need score >= {MIN_TOTAL_SCORE} and pass)")
    ok = overall and total >= MIN_TOTAL_SCORE
    if not ok:
        print("  FAIL: default mode is not green")
    return ok, total


def _check_l3_agreement() -> tuple[bool, dict[str, object]]:
    samples = [s for s in load_samples(level="l3") if "suite:golden" in (s.tags or [])]
    info = l3_reviewer_agreement(samples)
    print("[verify] L3 reviewer agreement (Cohen's kappa):")
    if not info.get("available"):
        print(f"  SKIP: {info.get('reason')}")
        return False, info
    kp = info.get("kappa_passed")
    kq = info.get("kappa_quality_bucket")
    print(f"  golden samples with reviewer pairs: {info.get('sample_count')}")
    print(f"  kappa(passed)        = {kp}  (need >= {KAPPA_THRESHOLD})")
    print(f"  kappa(quality bucket)= {kq}")
    ok = bool(info.get("pass_kappa_passed"))
    if not ok:
        print(f"  FAIL: kappa(passed) {kp} < {KAPPA_THRESHOLD}")
    return ok, info


def main() -> int:
    results: list[tuple[str, bool]] = []
    ok, _ = _check_counts()
    results.append(("counts", ok))
    ok, _ = _check_coverage()
    results.append(("coverage", ok))
    ok, _ = _check_l2_real_ratio()
    results.append(("l2_real_ratio", ok))
    ok, _ = _check_reproducibility()
    results.append(("reproducibility+perf", ok))
    ok, _ = _check_default_green()
    results.append(("default_green", ok))
    ok, _ = _check_l3_agreement()
    results.append(("l3_agreement", ok))

    print()
    print("=" * 60)
    print("  Eval Dataset Verification Summary")
    print("=" * 60)
    all_ok = True
    for name, passed in results:
        flag = "PASS" if passed else "FAIL"
        print(f"  [{flag}] {name}")
        if not passed:
            all_ok = False
    print("=" * 60)
    report = os.path.join(EVAL_ROOT, "reports", "verify.json")
    os.makedirs(os.path.dirname(report), exist_ok=True)
    with open(report, "w", encoding="utf-8") as f:
        json.dump({"all_passed": all_ok, "checks": dict(results)}, f, ensure_ascii=False, indent=2)
    print(f"[verify] report saved -> {report}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())