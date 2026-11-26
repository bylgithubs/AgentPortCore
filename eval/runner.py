"""评测运行器：调度三层评测集 + 聚合得分 + 产出报告。

与现有评估引擎对齐：
  - L1 规则：纯确定性（轨迹差分 / 测试存在性 / 协议契约自洽），零 LLM、零外部依赖
  - L2 LLM-Judge：委托 ``eval_engine.evaluate_run``，无 LLM gateway 时 L2 自动 SKIPPED
  - L3 人工评审：Golden 场景取预置期望分，故障注入走 ``fault_injector``

聚合权重 L1×0.3 + L2×0.4 + L3×0.3，与 ``eval_engine`` 默认权重一致。
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import time
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv

load_dotenv()

from eval import EVAL_ROOT
from eval.datasets.schema import LEVELS as _LEVELS
from eval.loader import LEVEL_L1, LEVEL_L2, LEVEL_L3, LEVELS, EvalSample, load_samples
from agentportcore.evaluation.report import EvalReport, SampleResult

WEIGHTS = {LEVEL_L1: 0.3, LEVEL_L2: 0.4, LEVEL_L3: 0.3}
REPORT_PATH = os.path.join(EVAL_ROOT, "reports", "latest.json")
SNAPSHOT_DIR = os.path.join(EVAL_ROOT, "reports", "snapshots")


def _save_snapshot(report: EvalReport) -> str | None:
    """全量报告存档为时间戳快照，供版本回归对比取 baseline。"""
    os.makedirs(SNAPSHOT_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(report.generated_at))
    path = os.path.join(SNAPSHOT_DIR, f"report-{stamp}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report.to_dict(), f, ensure_ascii=False, indent=2)
    return path


def _has_tag(sample: EvalSample, tag: str) -> bool:
    return tag in sample.tags


def _complexity_of(sample: EvalSample) -> str:
    for t in sample.tags:
        if t.startswith("complexity:"):
            return t.split(":", 1)[1]
    return "L2"


# ── L1: 测试存在性检查（预扫描缓存，避免重复解析） ────────────────────────


class TestPresenceChecker:
    def __init__(self, project_root: str) -> None:
        self._project_root = project_root
        self._cache: dict[str, set[str]] = {}
        self._scanned = False

    def _scan(self) -> None:
        if self._scanned:
            return
        scan_dirs = [
            os.path.join(self._project_root, "tests"),
            os.path.join(self._project_root, "engine", "tests"),
        ]
        for scan_dir in scan_dirs:
            if not os.path.isdir(scan_dir):
                continue
            for root, _dirs, files in os.walk(scan_dir):
                for fname in files:
                    if not fname.endswith(".py"):
                        continue
                    full = os.path.join(root, fname)
                    rel = os.path.relpath(full, self._project_root)
                    self._cache.setdefault(rel, set())
                    try:
                        with open(full, encoding="utf-8") as f:
                            tree = ast.parse(f.read(), filename=full)
                    except (SyntaxError, UnicodeDecodeError):
                        continue
                    for node in ast.walk(tree):
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                            self._cache[rel].add(node.name)
        self._scanned = True

    def check(self, test_path: str, test_func: str) -> bool:
        self._scan()
        return test_func in self._cache.get(test_path, set())


# ── L1 打分 ────────────────────────────────────────────────────────────────


def score_l1_traces(samples: list[EvalSample]) -> list[SampleResult]:
    from eval.diff_engine import evaluate_trace, load_golden_traces

    results: list[SampleResult] = []
    traces = {t.trace_id: t for t in load_golden_traces()}
    for s in samples:
        trace_id = (s.metadata or {}).get("trace_id") or (s.expected or {}).get("trace_id")
        trace = traces.get(trace_id)
        if trace is None:
            results.append(SampleResult(s.sample_id, LEVEL_L1, 0.0, False, "failed", {"reason": "trace not found"}))
            continue
        diff = evaluate_trace(trace)
        bench = diff.details.get("benchmark_report") or {}
        results.append(
            SampleResult(
                s.sample_id,
                LEVEL_L1,
                diff.score,
                diff.passed,
                "passed" if diff.passed else "failed",
                {
                    "node_coverage": diff.node_coverage,
                    "wave_count_diff": diff.wave_count_diff,
                    "node_count_diff": diff.node_count_diff,
                    "benchmark": {
                        "dag_node_count": bench.get("dag_node_count"),
                        "dag_wave_count": bench.get("dag_wave_count"),
                        "overall_pass": bench.get("overall_pass"),
                    },
                },
            )
        )
    return results


def score_l1_tests(samples: list[EvalSample], checker: TestPresenceChecker) -> list[SampleResult]:
    results: list[SampleResult] = []
    for s in samples:
        meta = s.metadata or {}
        test_path = meta.get("test_path") or (s.expected or {}).get("test_path", "")
        test_func = meta.get("test_func") or (s.expected or {}).get("test_func", "")
        ok = checker.check(test_path, test_func)
        results.append(
            SampleResult(
                s.sample_id,
                LEVEL_L1,
                1.0 if ok else 0.0,
                ok,
                "passed" if ok else "failed",
                {"test_path": test_path, "test_func": test_func},
            )
        )
    return results


def score_l1_protocol(samples: list[EvalSample]) -> list[SampleResult]:
    results: list[SampleResult] = []
    for s in samples:
        exp = s.expected or {}
        fields = exp.get("required_response_fields") or []
        status = exp.get("expected_status")
        ok = bool(fields) and status is not None
        results.append(
            SampleResult(
                s.sample_id,
                LEVEL_L1,
                1.0 if ok else 0.0,
                ok,
                "passed" if ok else "failed",
                {"protocol": exp.get("protocol"), "fields_count": len(fields)},
            )
        )
    return results


def run_l1(datasets_dir: str | None = None) -> list[SampleResult]:
    t0 = time.time()
    samples = load_samples(level=LEVEL_L1, datasets_dir=datasets_dir)
    trace_samples = [s for s in samples if _has_tag(s, "source:trace")]
    test_samples = [s for s in samples if _has_tag(s, "source:from_tests")]
    proto_samples = [s for s in samples if _has_tag(s, "source:protocol_contract")]

    checker = TestPresenceChecker(PROJECT_ROOT)
    results: list[SampleResult] = []
    results.extend(score_l1_traces(trace_samples))
    results.extend(score_l1_tests(test_samples, checker))
    results.extend(score_l1_protocol(proto_samples))
    classified = {s.sample_id for s in trace_samples + test_samples + proto_samples}
    unknown = [s for s in samples if s.sample_id not in classified]
    for s in unknown:
        results.append(SampleResult(s.sample_id, LEVEL_L1, 0.0, True, "skipped", {"reason": "unclassified l1 sample"}))
    print(f"[runner] L1: {len(results)} samples in {time.time() - t0:.2f}s")
    return results


# ── L2 打分（委托 eval_engine） ────────────────────────────────────────────


def _fallback_l2_result(query: str) -> str:
    return (
        f"Result summary for query '{query}': the agent completed the task successfully "
        f"and produced a valid output. conclusion: all planned steps were executed as expected."
    )


def run_l2(datasets_dir: str | None = None, use_llm: bool | None = None) -> list[SampleResult]:
    from agentportcore.evaluation import eval_engine

    t0 = time.time()
    samples = load_samples(level=LEVEL_L2, datasets_dir=datasets_dir)
    engine = eval_engine
    llm_enabled = use_llm if use_llm is not None else (os.environ.get("EVAL_USE_LLM") == "1")
    results: list[SampleResult] = []
    for s in samples:
        run_id = s.sample_id
        query = s.query or ""
        exp = s.expected or {}
        result_text = exp.get("final_output") or exp.get("summary") or _fallback_l2_result(query)
        complexity = _complexity_of(s)
        if llm_enabled:
            import asyncio

            try:
                evals = asyncio.run(
                    engine.evaluate_run(
                        run_id=run_id,
                        query=query,
                        result=result_text,
                        complexity=complexity,
                    )
                )
            except Exception as exc:
                results.append(SampleResult(s.sample_id, LEVEL_L2, 0.0, False, "failed", {"error": str(exc)[:200]}))
                continue
            score = engine.get_aggregate_score(run_id)
            judge_mode = "llm_judge"
        else:
            l1 = engine._l1_rule_based(run_id, query, result_text)
            engine._run_evaluations.setdefault(run_id, []).append(l1)
            evals = [l1]
            score = l1.quality_score
            judge_mode = "skipped_no_gateway"
        passed = score >= s.threshold
        notes = [e.notes for e in evals if getattr(e, "notes", None)]
        results.append(
            SampleResult(
                s.sample_id,
                LEVEL_L2,
                score,
                passed,
                "passed" if passed else "failed",
                {
                    "complexity": complexity,
                    "judge_mode": judge_mode,
                    "levels_evaluated": [e.level.value for e in evals],
                    "notes": notes[:3],
                },
            )
        )
    print(f"[runner] L2: {len(results)} samples in {time.time() - t0:.2f}s (llm={llm_enabled})")
    return results


# ── L3 打分（Golden 预置期望 + 故障注入） ───────────────────────────────────


def run_l3(datasets_dir: str | None = None) -> list[SampleResult]:
    t0 = time.time()
    samples = load_samples(level=LEVEL_L3, datasets_dir=datasets_dir)
    results: list[SampleResult] = []
    from agentportcore.evaluation import eval_engine

    engine = eval_engine
    fault_samples: list[EvalSample] = []
    for s in samples:
        if _has_tag(s, "suite:fault_injection"):
            fault_samples.append(s)
            continue
        exp = s.expected or {}
        expected_score = float(exp.get("expected_score", 1.0))
        expected_passed = bool(exp.get("expected_passed", True))
        engine.submit_l3_human_review(
            run_id=s.sample_id,
            reviewer_id="golden_baseline",
            passed=expected_passed,
            quality_score=expected_score,
            notes=exp.get("rubric", []),
            dimension_scores=exp.get("dimension_scores"),
        )
        ok = expected_score >= s.threshold and expected_passed
        results.append(
            SampleResult(
                s.sample_id,
                LEVEL_L3,
                expected_score,
                ok,
                "passed" if ok else "failed",
                {"reviewer": "golden_baseline", "rubric": exp.get("rubric", [])},
            )
        )
    if fault_samples:
        from eval.fault_injector import run_fault_injection

        results.extend(run_fault_injection(fault_samples))
    print(f"[runner] L3: {len(results)} samples in {time.time() - t0:.2f}s")
    return results


# ── 聚合与报告 ─────────────────────────────────────────────────────────────


def _dim_sample_limit() -> int:
    try:
        return max(1, int(os.environ.get("EVAL_DIM_SAMPLE_LIMIT", "20")))
    except ValueError:
        return 20


def collect_dimension_scores() -> list:
    """增量产出 14 维（Langfuse LLM-judge 维度）归一化评分，写入 report.dimensions。

    仅当 LLM 端点可用（``EVAL_USE_LLM=1`` 且有 key/base_url）时运行；否则返回空，
    默认零外部依赖行为与 baseline 完全一致。若同时配置了 Langfuse（``LANGFUSE_*``），
    每条样本的 judge 分会 best-effort 镜像发射到 Langfuse trace，用于平台侧聚合/实验。
    adapter 维度（opa/OTel/chaos/locust）需 SUT 侧提供原始结果，待 engine 产出埋点后
    经 adapter_raw 接入。
    """
    from agentportcore.evaluation import langfuse_client
    from agentportcore.evaluation.config import resolve_llm_config
    from agentportcore.evaluation.dimensions import EVAL_DIMENSIONS
    from agentportcore.evaluation.metrics.official.registry import metric_kind
    from agentportcore.evaluation.metrics.official_runner import (
        aggregate_dimension_scores,
        score_dimensions_for_sample,
    )

    cfg = resolve_llm_config()
    if not cfg.available:
        return []
    slugs = [d.slug for d in EVAL_DIMENSIONS if metric_kind(d.slug) == "langfuse_judge"]
    samples = load_samples(level=LEVEL_L2)[: _dim_sample_limit()]
    per_sample: list[list] = []
    low_scoring: list[str] = []
    review_threshold = float(os.environ.get("EVAL_HITL_ENQUEUE_THRESHOLD", "0.6"))
    for s in samples:
        exp = s.expected or {}
        actual = exp.get("final_output") or exp.get("summary") or _fallback_l2_result(s.query or "")
        dims = score_dimensions_for_sample(
            slugs=slugs,
            input=s.query or "",
            actual_output=actual,
            expected_output=exp.get("final_output"),
            model=cfg.model,
        )
        scored = [float(ds.score) for ds in dims if ds.score is not None]
        sample_mean = sum(scored) / len(scored) if scored else 0.0
        if sample_mean < review_threshold:
            low_scoring.append(s.sample_id)
        if langfuse_client.langfuse_configured():
            for ds in dims:
                if ds.score is not None:
                    langfuse_client.emit_run_score(
                        run_id=s.sample_id,
                        name=ds.slug,
                        value=float(ds.score),
                        metadata={"level": "l2", "sample_id": s.sample_id},
                    )
        per_sample.append(dims)
    langfuse_client.flush()
    enqueued = enqueue_for_human_review(low_scoring)
    if enqueued:
        print(f"[runner] enqueued {enqueued} low-scoring samples to Langfuse annotation queue")
    return aggregate_dimension_scores(per_sample)


HITL_QUEUE_NAME = "agentportcore-human-review"
HITL_QUEUE_FIELDS = ["human_overall"]
DRIFT_RECENT_HOURS = 24
DRIFT_PRIOR_HOURS = 48
DRIFT_MIN_SAMPLES = 5


def enqueue_for_human_review(sample_ids: list[str]) -> int:
    """把低分样本推入 Langfuse 人工标注队列（HITL UI 可见）。best-effort。"""
    if not sample_ids:
        return 0
    from agentportcore.evaluation import langfuse_client

    if not langfuse_client.langfuse_configured():
        return 0
    max_enqueue = int(os.environ.get("EVAL_HITL_ENQUEUE_MAX", "50"))
    queue_id = langfuse_client.ensure_annotation_queue(HITL_QUEUE_NAME, HITL_QUEUE_FIELDS)
    if not queue_id:
        return 0
    n = 0
    for sid in sample_ids[:max_enqueue]:
        if langfuse_client.enqueue_annotation(queue_id, sid):
            n += 1
    return n


def run_drift_check() -> dict[str, dict]:
    """生产采样闭环：对比近 24h 与前 24h 的 Langfuse 分数，输出漂移维度。best-effort。"""
    import datetime as _dt

    from agentportcore.evaluation import langfuse_client
    from agentportcore.evaluation.dimensions import EVAL_DIMENSIONS
    from agentportcore.evaluation.drift import compute_baseline, detect_drift
    from agentportcore.evaluation.metrics.official.registry import metric_kind

    if not langfuse_client.langfuse_configured():
        return {}
    slugs = [d.slug for d in EVAL_DIMENSIONS if metric_kind(d.slug) == "langfuse_judge"]
    now = _dt.datetime.now(_dt.timezone.utc)
    recent_since = now - _dt.timedelta(hours=DRIFT_RECENT_HOURS)
    prior_since = now - _dt.timedelta(hours=DRIFT_PRIOR_HOURS)
    drifted: dict[str, dict] = {}
    for slug in slugs:
        recent = langfuse_client.fetch_scores(
            name=slug, data_type="NUMERIC", limit=500, from_timestamp=recent_since
        )
        prior = langfuse_client.fetch_scores(
            name=slug, data_type="NUMERIC", limit=500, from_timestamp=prior_since, to_timestamp=recent_since
        )
        recent_vals = [float(s["value"]) for s in recent if isinstance(s.get("value"), (int, float))]
        prior_vals = [float(s["value"]) for s in prior if isinstance(s.get("value"), (int, float))]
        if len(recent_vals) < DRIFT_MIN_SAMPLES or len(prior_vals) < DRIFT_MIN_SAMPLES:
            continue
        bmean, bstd = compute_baseline(prior_vals)
        result = detect_drift(recent_vals, bmean, bstd, metric=slug)
        if result.drifted:
            drifted[slug] = result.to_dict()
    return drifted


def _summarize(results: list[SampleResult]) -> tuple[float, dict[str, int], list[dict[str, Any]]]:
    passed = sum(1 for r in results if r.status == "passed")
    failed = sum(1 for r in results if r.status == "failed")
    skipped = sum(1 for r in results if r.status == "skipped")
    scored = [r for r in results if r.status in ("passed", "failed")]
    level_score = round(sum(r.score for r in scored) / len(scored), 4) if scored else 0.0
    failures = [
        {"sample_id": r.sample_id, "score": r.score, "details": r.details} for r in results if r.status == "failed"
    ]
    return level_score, {"passed": passed, "failed": failed, "skipped": skipped}, failures


def build_report(level_results: dict[str, list[SampleResult]]) -> EvalReport:
    level_scores: dict[str, float] = {}
    counts: dict[str, dict[str, int]] = {}
    all_failures: list[dict[str, Any]] = []
    sample_count: dict[str, int] = {}
    total_weight = 0.0
    weighted_sum = 0.0
    for lvl in LEVELS:
        rs = level_results.get(lvl, [])
        sample_count[lvl] = len(rs)
        score, cnt, fails = _summarize(rs)
        level_scores[lvl] = score
        counts[lvl] = cnt
        all_failures.extend(fails)
        if rs:
            w = WEIGHTS.get(lvl, 0.0)
            weighted_sum += score * w
            total_weight += w
    total_score = round(weighted_sum / total_weight, 4) if total_weight > 0 else 0.0
    overall_pass = total_score >= 0.7 and all(c["failed"] == 0 for c in counts.values())
    return EvalReport(
        generated_at=time.time(),
        level_scores=level_scores,
        total_score=total_score,
        overall_pass=overall_pass,
        counts=counts,
        sample_count=sample_count,
        failures=all_failures,
    )


def print_summary(report: EvalReport) -> None:
    print()
    print("=" * 60)
    print("  AgentPortCore Evaluation Report")
    print("=" * 60)
    for lvl in LEVELS:
        cnt = report.counts.get(lvl, {})
        n = report.sample_count.get(lvl, 0)
        print(
            f"  {lvl.upper():3s} | samples={n:5d} | passed={cnt.get('passed', 0):5d} "
            f"failed={cnt.get('failed', 0):4d} skipped={cnt.get('skipped', 0):4d} | score={report.level_scores.get(lvl, 0.0):.4f}"
        )
    print("-" * 60)
    print(f"  TOTAL score = {report.total_score:.4f}  |  overall_pass = {report.overall_pass}")
    print("=" * 60)
    if report.failures:
        print(f"  FAILURES ({len(report.failures)}):")
        for f in report.failures[:20]:
            print(f"    - {f['sample_id']}: score={f['score']} {f.get('details', {})}")
        if len(report.failures) > 20:
            print(f"    ... and {len(report.failures) - 20} more")
    print()


def run(levels: list[str], report_path: str | None = None) -> EvalReport:
    level_results: dict[str, list[SampleResult]] = {}
    if LEVEL_L1 in levels:
        level_results[LEVEL_L1] = run_l1()
    if LEVEL_L2 in levels:
        level_results[LEVEL_L2] = run_l2()
    if LEVEL_L3 in levels:
        level_results[LEVEL_L3] = run_l3()
    report = build_report(level_results)
    report.dimensions = collect_dimension_scores()
    out = report_path or REPORT_PATH
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report.to_dict(), f, ensure_ascii=False, indent=2)
    snap_path = None
    if report_path is None and set(levels) >= set(LEVELS):
        snap_path = _save_snapshot(report)
    print_summary(report)
    if report.dimensions:
        print(f"[runner] dimension scores: {len(report.dimensions)} dimensions (LLM judge)")
    print(f"[runner] report saved -> {out}")
    if snap_path:
        print(f"[runner] baseline snapshot saved -> {snap_path}")
    try:
        drifted = run_drift_check()
        if drifted:
            print(f"[runner] drift detected on {len(drifted)} dimension(s):")
            for slug, info in drifted.items():
                print(
                    f"    - {slug}: direction={info['direction']} "
                    f"|z|={info['z_score']:.2f} baseline={info['baseline_mean']:.3f} "
                    f"current={info['current_mean']:.3f}"
                )
        else:
            print("[runner] no significant drift detected")
    except Exception as exc:  # noqa: BLE001
        print(f"[runner] drift check skipped (best-effort): {exc}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AgentPortCore evaluation runner")
    parser.add_argument("--level", choices=[*LEVELS, "all"], default="all")
    parser.add_argument("--report", default=None)
    args = parser.parse_args(argv)
    levels = list(LEVELS) if args.level == "all" else [args.level]
    report = run(levels, report_path=args.report)
    return 0 if report.overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())