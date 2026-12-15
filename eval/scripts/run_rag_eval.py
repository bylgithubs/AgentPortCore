"""RAG 检索质量门禁专用入口（hits@k / recall@k / MRR / NDCG）。

整合原 ``engine/scripts/eval_ragas.py`` 的能力，消除平行评测体系：
  * 测量统一：复用 ``run_experiment.run_platform_measurement`` 同一 v4 管线
    （健康检查 / 超时守护 / 降级判定），仅注入 RAG task + evaluator，不双轨。
  * 决策统一：阈值从 ``gate_config.yaml`` 的 ``rag.blocking_thresholds`` 读取
    （原 CI 内联 hits@1>=0.25 / hits@5>=0.55 收敛于此），本地离线测量为结论来源。
  * 内核统一：排序指标数学下沉到 ``evaluation.scorers.retrieval_metrics``，
    引擎运行时 API 与本门禁共用，口径一致。

与 L1/L2/L3 主门禁的关系：RAG 是独立维度（决策模型为多指标均值阈值，而非加权
总分），故专用入口，不强行并入主决策流；但平台测量 / 配置 / 内核全链路统一，
不再有自建报告。专用入口是项目既有范式（同 ``capacity_gate.py``）。

用法：
  uv run python eval/scripts/run_rag_eval.py --kb-id <KB_ID>
  uv run python eval/scripts/run_rag_eval.py --kb-id <KB_ID> --max-questions 30 --json
  uv run python eval/scripts/run_rag_eval.py --kb-id <KB_ID> --skip-platform   # 仅本地测量，不落库
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv

load_dotenv()

from eval import EVAL_ROOT
from eval.rag_gate import (
    RAG_DEFAULT_BLOCKING_THRESHOLDS,
    RAG_EVALUATORS,
    aggregate_rag_scores,
    build_rag_items,
    collect_rag_scores_from_result,
    rag_retrieval_task,
    run_rag_gate_offline,
)
from eval.scripts.run_experiment import (
    CONFIG_PATH as MAIN_CONFIG_PATH,
)
from eval.scripts.run_experiment import (
    audit,
    load_config,
    run_platform_measurement,
)

REPORT_PATH = os.path.join(EVAL_ROOT, "reports", "latest-rag-gate.json")


def _local_metric_name(config_key: str) -> str:
    """gate_config.rag 阈值键（如 hits_at_1）→ 本地/平台落库指标名（rag_hits_at_1）。"""
    return "rag_" + config_key


def _resolve_kb_id(args: argparse.Namespace, config: dict[str, Any]) -> str:
    if args.kb_id:
        return args.kb_id
    env_kb = os.environ.get("EVAL_RAG_KB_ID") or ""
    if env_kb:
        return env_kb
    rag_cfg = config.get("rag") or {}
    return str(rag_cfg.get("kb_id") or "")


async def _generate_benchmark(kb_id: str, *, max_questions: int, seed: int, uid: str) -> list[Any]:
    from agentportcore.engine.infrastructure.knowledge.evaluations.service import (
        generate_and_save_benchmark,
    )

    return await generate_and_save_benchmark(kb_id, uid=uid, max_questions=max_questions, seed=seed)


def decide(
    local: dict[str, Any],
    thresholds: dict[str, float],
) -> dict[str, Any]:
    """本地离线测量为唯一决策源：各阻断指标均值 vs 阈值，任一不达标即 BLOCK。"""
    passed = True
    reasons: list[str] = []
    metrics = local.get("metrics") or {}
    err = local.get("error")
    if err:
        return {
            "passed": False,
            "reasons": [f"RAG retrieval measurement failed (fail-closed): {err}"],
            "breaches": [],
        }
    for key, threshold in thresholds.items():
        name = _local_metric_name(key)
        value = float(metrics.get(name, 0.0))
        if value < threshold:
            passed = False
            reasons.append(f"{name} {value:.4f} below threshold {threshold}")
        else:
            reasons.append(f"{name} {value:.4f} >= {threshold}")
    return {"passed": passed, "reasons": reasons, "breaches": []}


def _print_summary(
    decision: dict[str, Any],
    local: dict[str, Any],
    platform_metrics: dict[str, float] | None,
    experiment_url: str | None,
    duration: float,
) -> None:
    print()
    print("=" * 64)
    print("  RAG Retrieval Quality Gate")
    print("=" * 64)
    metrics = local.get("metrics") or {}
    for name, value in metrics.items():
        marker = ""
        if platform_metrics is not None and name in platform_metrics:
            pv = platform_metrics[name]
            marker = f"  (v4={pv:.4f})"
        print(f"  {name:18s}: {value:.4f}{marker}")
    print("-" * 64)
    for r in decision["reasons"]:
        print(f"  - {r}")
    if experiment_url:
        print(f"  experiment_url: {experiment_url}")
    print(f"  decision: {'PASS' if decision['passed'] else 'BLOCK'}")
    print(f"  duration: {duration:.2f}s  (samples={local.get('total')})")
    print("=" * 64)
    print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RAG retrieval quality gate (hits@k/MRR/NDCG) via unified v4 pipeline")
    parser.add_argument("--kb-id", default=None, help="Knowledge base ID (or $EVAL_RAG_KB_ID / gate_config.rag.kb_id)")
    parser.add_argument("--strategy", default=None, help="retrieval strategy (default: gate_config.rag.strategy)")
    parser.add_argument("--top-k", type=int, default=None, help="top-k (default: gate_config.rag.top_k)")
    parser.add_argument("--max-questions", type=int, default=None, help="benchmark QA pair limit")
    parser.add_argument("--seed", type=int, default=None, help="benchmark generation seed")
    parser.add_argument("--uid", default=None, help="user id for benchmark/retrieval")
    parser.add_argument("--env", default="dev", help="AGENTHEXCORE_ENV (default: dev)")
    parser.add_argument("--config", default=MAIN_CONFIG_PATH)
    parser.add_argument("--output", default=None, help="report JSON path (default: eval/reports/latest-rag-gate.json)")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON decision")
    parser.add_argument("--skip-platform", action="store_true", help="skip v4 measurement, local decision only")
    parser.add_argument(
        "--allow-platform-degraded", action="store_true", help="v4 failure does not block (local decision stands)"
    )
    parser.add_argument("--run-name", default=None, help="v4 experiment run name")
    args = parser.parse_args(argv)

    os.environ.setdefault("AGENTHEXCORE_ENV", args.env)

    t0 = time.time()
    config = load_config(args.config)
    rag_cfg = config.get("rag") or {}
    strategy = args.strategy or rag_cfg.get("strategy", "hybrid_rerank")
    top_k = int(args.top_k if args.top_k is not None else rag_cfg.get("top_k", 10))
    max_questions = int(args.max_questions if args.max_questions is not None else rag_cfg.get("max_questions", 20))
    seed = int(args.seed if args.seed is not None else rag_cfg.get("seed", 42))
    uid = args.uid or rag_cfg.get("uid", "eval-user")
    thresholds = dict(rag_cfg.get("blocking_thresholds") or RAG_DEFAULT_BLOCKING_THRESHOLDS)
    experiment_name = rag_cfg.get("experiment_name", "agentportcore-rag-eval")

    kb_id = _resolve_kb_id(args, config)
    if not kb_id:
        print("[rag-gate] no kb-id provided (use --kb-id, $EVAL_RAG_KB_ID, or gate_config.rag.kb_id)", file=sys.stderr)
        return 2

    print(f"[rag-gate] generating benchmark for kb={kb_id} (max_questions={max_questions}, seed={seed})")
    try:
        benchmark = asyncio.run(_generate_benchmark(kb_id, max_questions=max_questions, seed=seed, uid=uid))
    except Exception as exc:
        print(f"[rag-gate] benchmark generation failed (fail-closed): {exc}", file=sys.stderr)
        return 1
    if not benchmark:
        print("[rag-gate] no benchmark QA generated (KB may be empty); fail-closed", file=sys.stderr)
        return 1
    print(f"[rag-gate] generated {len(benchmark)} benchmark QA pairs")

    items = build_rag_items(benchmark, kb_id=kb_id, strategy=strategy, top_k=top_k)

    # 本地离线测量（真实检索，门禁结论唯一来源）；检索结果写回 item.metadata 供 v4 复用
    local = run_rag_gate_offline(items, strategy=strategy, top_k=top_k, uid=uid)
    print(f"[rag-gate] local measurement: samples={local['total']} mrr={local['mrr']} ({local['duration_s']}s)")
    if local.get("error"):
        print(f"[rag-gate] local measurement error: {local['error']}", file=sys.stderr)

    experiment_url: str | None = None
    platform_ok = False
    platform_error: str | None = None
    platform_metrics: dict[str, float] | None = None

    if not args.skip_platform:
        platform_ok, result, platform_error = run_platform_measurement(
            config,
            items,
            run_name=args.run_name,
            task=rag_retrieval_task,
            evaluators=list(RAG_EVALUATORS),
            run_evaluators=[aggregate_rag_scores],
            experiment_name=experiment_name,
            source_tag="agentportcore-rag-gate",
        )
        if platform_ok:
            experiment_url = getattr(result, "experiment_url", None)
            platform_metrics = collect_rag_scores_from_result(result)
            print(f"[rag-gate] v4 measurement OK: {experiment_url}")
        else:
            print(f"[rag-gate] v4 measurement skipped/failed: {platform_error}", file=sys.stderr)
    else:
        print("[rag-gate] v4 measurement skipped (--skip-platform); deciding by local measurement only")

    decision = decide(local, thresholds)

    duration = time.time() - t0
    audit_lines: list[str] = []
    if not platform_ok and not args.skip_platform and not decision["passed"]:
        audit_lines.append(
            f"RAG_PLATFORM_FAIL_CLOSED kb={kb_id} strategy={strategy} "
            f"platform_error={platform_error} decision={'PASS' if decision['passed'] else 'BLOCK'}"
        )
    elif not platform_ok and not args.skip_platform and args.allow_platform_degraded:
        audit_lines.append(
            f"RAG_PLATFORM_DEGRADED_ALLOWED kb={kb_id} strategy={strategy} platform_error={platform_error}"
        )
    if audit_lines:
        audit(config, audit_lines)

    report = {
        "generated_at": time.time(),
        "kb_id": kb_id,
        "strategy": strategy,
        "top_k": top_k,
        "max_questions": max_questions,
        "seed": seed,
        "samples": local.get("total"),
        "local_metrics": local.get("metrics"),
        "platform_metrics": platform_metrics,
        "platform_ok": platform_ok,
        "platform_error": platform_error,
        "experiment_url": experiment_url,
        "thresholds": thresholds,
        "decision": "PASS" if decision["passed"] else "BLOCK",
        "reasons": decision["reasons"],
        "local_error": local.get("error"),
        "duration_s": round(duration, 3),
    }
    out_path = args.output or REPORT_PATH
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_summary(decision, local, platform_metrics, experiment_url, duration)

    return 0 if decision["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
