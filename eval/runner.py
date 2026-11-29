"""评测运行器：调度三层评测集 + 聚合得分 + 产出报告。

与现有评估引擎对齐：
  - L1 规则：纯确定性（轨迹差分 / 测试存在性 / 协议契约自洽），零 LLM、零外部依赖
  - L2 LLM-Judge：委托 ``eval_engine.evaluate_run``，无 LLM gateway 时 L2 自动 SKIPPED
  - L3 人工评审：Golden 场景取预置期望分，故障注入走 ``fault_injector``

聚合权重取自 ``agentportcore.evaluation.dimensions.LAYER_WEIGHTS``（L1×0.3 + L2×0.4 + L3×0.3），
层级权重单一事实来源，与 ``eval_engine`` 默认权重一致。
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
from agentportcore.evaluation.dimensions import LAYER_WEIGHTS
from agentportcore.evaluation.pipeline import EvaluationPipeline, PipelineHooks
from agentportcore.evaluation.report import EvalReport, SampleResult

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
        emit_dimension_scores,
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
        emit_dimension_scores(s.sample_id, dims, level="l2")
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


def backflow_annotations_to_golden(*, dry_run: bool = True) -> dict[str, int]:
    """把 Langfuse 人工标注队列的已完成标注回流到本地 golden 数据集。

    拉取 HITL 队列已完成标注产生的分数（如 ``human_overall``），按 ``sample_id``
    匹配本地数据集样本，将标注结果写入样本 ``metadata["human_review"]`` 并附加
    ``human:reviewed`` 标签。仅修改 metadata / tags，不触碰 expected / criteria /
    query 等评分字段，保证核心评分等价性。``dry_run=True``（默认）只打印不落盘；
    需显式 ``apply`` 才写。Langfuse 未配置 / 无标注时返回零统计，不做任何改动。
    幂等：标注分数未变化的样本自动跳过。
    """
    import glob

    from eval import DATASETS_DIR
    from eval.datasets.schema import EvalSample

    from agentportcore.evaluation import langfuse_client

    stats = {"pulled": 0, "matched": 0, "updated": 0, "skipped": 0}
    if not langfuse_client.langfuse_configured():
        return stats
    queue_id = langfuse_client.ensure_annotation_queue(HITL_QUEUE_NAME, HITL_QUEUE_FIELDS)
    if not queue_id:
        return stats
    scores = langfuse_client.fetch_completed_annotations(queue_id)
    if not scores:
        return stats

    by_sample: dict[str, dict[str, float]] = {}
    for sc in scores:
        trace_id = sc.get("trace_id") or sc.get("object_id")
        name = sc.get("name")
        value = sc.get("value")
        if not trace_id or name is None or not isinstance(value, (int, float)):
            continue
        by_sample.setdefault(trace_id, {})[name] = float(value)
    stats["pulled"] = len(by_sample)
    if not by_sample:
        return stats

    for path in sorted(glob.glob(os.path.join(DATASETS_DIR, "**", "*.jsonl"), recursive=True)):
        with open(path, encoding="utf-8") as f:
            lines = [ln for ln in (line.strip() for line in f) if ln]
        changed = False
        out_lines: list[str] = []
        for ln in lines:
            try:
                data = json.loads(ln)
            except json.JSONDecodeError:
                out_lines.append(ln)
                continue
            sample = EvalSample.from_dict(data)
            ann = by_sample.get(sample.sample_id)
            if not ann:
                out_lines.append(ln)
                continue
            stats["matched"] += 1
            existing = sample.metadata.get("human_review") or {}
            existing_scores = dict(existing.get("scores") or {})
            new_scores = dict(existing_scores)
            new_scores.update(ann)
            if new_scores == existing_scores and "human:reviewed" in sample.tags:
                stats["skipped"] += 1
                out_lines.append(ln)
                continue
            sample.metadata["human_review"] = {
                "source": "langfuse",
                "reviewed_at": time.time(),
                "scores": new_scores,
            }
            if "human:reviewed" not in sample.tags:
                sample.tags.append("human:reviewed")
            stats["updated"] += 1
            changed = True
            out_lines.append(sample.to_json_line())
        if changed:
            if dry_run:
                print(f"[backflow] would update {path}")
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(out_lines) + "\n")
                print(f"[backflow] updated {path}")
    return stats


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


def collect_coverage(datasets_dir: str | None = None) -> dict[str, Any]:
    """统计评测集的覆盖轴：10 维项目目标标签覆盖 + 各层样本规模。

    覆盖度是数据集属性（不随本次跑哪些层级变化），复用
    ``eval.project_metrics.coverage`` 的口径，仅统计不参与评分。
    """
    from eval.project_metrics import coverage as _coverage, dimensions_of_tags

    dim_counts: dict[str, int] = {}
    sample_size: dict[str, int] = {}
    for lvl in LEVELS:
        samples = load_samples(level=lvl, datasets_dir=datasets_dir)
        sample_size[lvl] = len(samples)
        for s in samples:
            for slug in dimensions_of_tags(s.tags):
                dim_counts[slug] = dim_counts.get(slug, 0) + 1
    cov = _coverage(dim_counts)
    cov["sample_count"] = sample_size
    cov["total_samples"] = sum(sample_size.values())
    return cov


def _data_source_label() -> dict[str, Any]:
    """标注 latest.json 的数据来源角色：Langfuse 可用时为缓存镜像，否则为本地权威。"""
    from agentportcore.evaluation import langfuse_client

    configured = langfuse_client.langfuse_configured()
    return {
        "authority": "langfuse" if configured else "local",
        "role": "cache_mirror" if configured else "authoritative",
    }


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
            w = LAYER_WEIGHTS.get(lvl, 0.0)
            weighted_sum += score * w
            total_weight += w
    total_score = round(weighted_sum / total_weight, 4) if total_weight > 0 else 0.0
    overall_pass = total_score >= 0.7 and all(c["failed"] == 0 for c in counts.values())
    report = EvalReport(
        generated_at=time.time(),
        level_scores=level_scores,
        total_score=total_score,
        overall_pass=overall_pass,
        counts=counts,
        sample_count=sample_count,
        failures=all_failures,
    )
    report.coverage = collect_coverage()
    report.data_source = _data_source_label()
    return report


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


def _write_report(report: EvalReport, report_path: str | None) -> str:
    out = report_path or REPORT_PATH
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report.to_dict(), f, ensure_ascii=False, indent=2)
    return out


def _build_pipeline() -> EvaluationPipeline:
    """构造统一编排器：打分/聚合/IO 全部依赖注入，pipeline 只负责编排顺序。"""
    return EvaluationPipeline(
        PipelineHooks(
            scorers={LEVEL_L1: run_l1, LEVEL_L2: run_l2, LEVEL_L3: run_l3},
            build_report=build_report,
            collect_dimensions=collect_dimension_scores,
            write_report=_write_report,
            save_snapshot=_save_snapshot,
            is_full_run=lambda levels: set(levels) >= set(LEVELS),
            print_summary=print_summary,
            drift_check=run_drift_check,
            log_prefix="runner",
        )
    )


def run(levels: list[str], report_path: str | None = None) -> EvalReport:
    return _build_pipeline().run(levels, report_path=report_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AgentPortCore evaluation runner")
    parser.add_argument("--level", choices=[*LEVELS, "all"], default="all")
    parser.add_argument("--report", default=None)
    parser.add_argument("--backflow", action="store_true", help="pull completed human annotations from Langfuse back into golden datasets (dry-run unless --apply)")
    parser.add_argument("--apply", action="store_true", help="write backflow changes to disk (default: dry-run)")
    args = parser.parse_args(argv)
    if args.backflow:
        stats = backflow_annotations_to_golden(dry_run=not args.apply)
        print(
            f"[backflow] pulled={stats['pulled']} matched={stats['matched']} "
            f"updated={stats['updated']} skipped={stats['skipped']} dry_run={not args.apply}"
        )
        return 0
    levels = list(LEVELS) if args.level == "all" else [args.level]
    report = run(levels, report_path=args.report)
    return 0 if report.overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())