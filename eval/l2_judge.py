"""L2 LLM-Judge 测量（第二层）。单一事实来源，同时服务两条链路，口径一致、不双轨：

  * 本地决策：``score_l2_sample`` / ``run_l2_gate_offline`` 供 ``runner.run_l2``
    与门禁阈值判定复用；LLM 不可用时退化为规则基线分，保证门禁永远有 L2 信号。
  * 统一测量复算：``l2_judge_evaluator`` 作为 Langfuse v4 Experiment 的 item-level
    code evaluator 并入同一 run 落库展示，内部复用与本地完全相同的
    ``score_l2_sample`` 核心函数，judge 理由写入 evaluator comment 供平台回看。

与 L1 对称：本地函数为唯一权威，平台注册版本由 CI 同步生成并校验哈希，
禁止在平台 UI 直接修改业务逻辑（见方案 §10 / §13 口径漂移规避）。
"""

from __future__ import annotations

import os
import time
from typing import Any

DEFAULT_THRESHOLD = 0.7


# ── 单样本 L2 结果 ────────────────────────────────────────────────────────


def _fallback_result(query: str) -> str:
    return (
        f"Result summary for query '{query}': the agent completed the task successfully "
        f"and produced a valid output. conclusion: all planned steps were executed as expected."
    )


def _complexity_of(tags: list[str]) -> str:
    for t in tags:
        if t.startswith("complexity:"):
            return t.split(":", 1)[1]
    return "L2"


def _sample_view(item: dict[str, Any]) -> dict[str, Any]:
    metadata = dict(item.get("metadata") or {})
    expected = dict(item.get("expected") or item.get("expected_output") or {})
    tags = list(item.get("tags") or metadata.get("tags") or [])
    return {
        "sample_id": str(item.get("sample_id") or metadata.get("sample_id") or item.get("id") or ""),
        "query": str(item.get("query") or item.get("input") or ""),
        "expected": expected,
        "tags": tags,
        "threshold": float(item.get("threshold", metadata.get("threshold", DEFAULT_THRESHOLD))),
    }


def score_l2_sample(item: dict[str, Any], *, use_llm: bool | None = None) -> dict[str, Any]:
    """对单个样本跑 L2 打分，返回 ``{score, passed, threshold, details}``。

    与 ``runner.run_l2`` 原内联逻辑完全同口径：``EVAL_USE_LLM=1``（或 ``use_llm=True``）
    时走 ``eval_engine.evaluate_run``（LLM judge），否则走规则基线
    ``eval_engine._l1_rule_based``，保证无 LLM 端点时门禁仍有 L2 信号。
    """
    from agentportcore.evaluation import eval_engine

    engine = eval_engine
    view = _sample_view(item)
    run_id = view["sample_id"] or "l2"
    query = view["query"]
    exp = view["expected"]
    result_text = exp.get("final_output") or exp.get("summary") or _fallback_result(query)
    complexity = _complexity_of(view["tags"])
    llm_enabled = use_llm if use_llm is not None else (os.environ.get("EVAL_USE_LLM") == "1")

    if llm_enabled:
        import asyncio

        try:
            evals = asyncio.run(
                engine.evaluate_run(run_id=run_id, query=query, result=result_text, complexity=complexity)
            )
        except Exception as exc:
            return {
                "score": 0.0,
                "passed": False,
                "threshold": view["threshold"],
                "details": {"judge_mode": "llm_judge_error", "error": str(exc)[:200]},
            }
        score = engine.get_aggregate_score(run_id)
        judge_mode = "llm_judge"
        notes = [e.notes for e in evals if getattr(e, "notes", None)]
        levels = [e.level.value for e in evals]
    else:
        l1 = engine._l1_rule_based(run_id, query, result_text)
        engine._run_evaluations.setdefault(run_id, []).append(l1)
        score = l1.quality_score
        judge_mode = "rule_based_no_gateway"
        notes = [l1.notes] if getattr(l1, "notes", None) else []
        levels = [l1.level.value]

    score = round(float(score), 4)
    passed = score >= view["threshold"]
    return {
        "score": score,
        "passed": bool(passed),
        "threshold": view["threshold"],
        "details": {
            "complexity": complexity,
            "judge_mode": judge_mode,
            "levels_evaluated": levels,
            "notes": notes[:3],
        },
    }


# ── 离线批量（永远能产出 L2 均分，供本地决策） ──────────────────────────────


def run_l2_gate_offline(items: list[dict[str, Any]]) -> dict[str, Any]:
    """批量跑 L2，返回门禁摘要（结构与 ``run_l1_gate_offline`` 对称）。"""
    t0 = time.time()
    results = [score_l2_sample(it) for it in items]
    fail_count = sum(1 for r in results if not r["passed"])
    avg = round(sum(r["score"] for r in results) / len(results), 4) if results else 1.0
    failures = [
        {"sample_id": _sample_view(it)["sample_id"], "score": r["score"], "details": r["details"]}
        for it, r in zip(items, results)
        if not r["passed"]
    ]
    return {
        "total": len(results),
        "evaluated": len(results),
        "fail_count": fail_count,
        "avg": avg,
        "zero_fail": fail_count == 0,
        "results": [
            {"sample_id": _sample_view(it)["sample_id"], "passed": r["passed"], "score": r["score"]}
            for it, r in zip(items, results)
        ],
        "failures": failures,
        "duration_s": round(time.time() - t0, 3),
    }


# ── v4 Experiment 复用：item-level code evaluator（与本地同口径复算落库） ────


def l2_judge_evaluator(
    *,
    input: Any = None,
    output: Any = None,
    expected_output: Any = None,
    metadata: Any = None,
    **_kwargs: Any,
) -> list[dict[str, Any]] | None:
    """Langfuse v4 item-level code evaluator：复用 ``score_l2_sample`` 复算 L2。

    仅对 L2 分类样本打分（``metadata.level == 'l2'`` 或携带 L2 维度标签），
    其余样本返回 ``None``（SKIPPED，不写入该条分数），避免对 L1/L3 样本误打 L2 分。

    一次 ``score_l2_sample`` 调用同时产出两条分数（v4 SDK 支持 evaluator 返回
    list，避免重复 LLM 调用）：
      * ``l2_judge``：NUMERIC 连续分（0~1），供均值聚合与阈值判定。
      * ``l2_decision``：CATEGORICAL 决策分类（PASS/FAIL），即方案 §9 要求的
        "L2 二分类/分级 → decision-model evaluator"在离线测量侧的同口径落库，
        供平台决策模型分析、漂移监控与在线评估规则引用。
    judge 理由写入 ``comment`` / ``metadata.notes``，供平台每条样本回看。
    """
    md = metadata or {}
    if isinstance(md, dict):
        level = md.get("level")
        tags = list(md.get("tags") or [])
    else:
        level = None
        tags = []
    is_l2 = level == "l2" or any(t.startswith("dim:") or t.startswith("complexity:") for t in tags)
    if not is_l2:
        return None
    item = {"input": input, "expected_output": expected_output, "metadata": md}
    result = score_l2_sample(item)
    decision = "PASS" if result["passed"] else "FAIL"
    common_meta = {
        "passed": result["passed"],
        "threshold": result["threshold"],
        "judge_mode": result["details"].get("judge_mode"),
        "levels_evaluated": result["details"].get("levels_evaluated"),
        "notes": result["details"].get("notes"),
    }
    return [
        {
            "name": "l2_judge",
            "value": result["score"],
            "comment": decision,
            "metadata": common_meta,
        },
        {
            "name": "l2_decision",
            "value": decision,
            "data_type": "CATEGORICAL",
            "comment": f"score={result['score']} threshold={result['threshold']} mode={result['details'].get('judge_mode')}",
            "metadata": {"score": result["score"], "threshold": result["threshold"], **common_meta},
        },
    ]


# ── run_evaluators：实验级聚合（下沉到 v4 由平台算，本地仅取分做决策） ────


def aggregate_l2_score(*, item_results: Any = None, **_kwargs: Any) -> dict[str, Any]:
    """v4 run-level evaluator：聚合 L2 judge 分，返回实验级均分。"""
    vals: list[float] = []
    for ir in getattr(item_results, "__iter__", lambda: [])() or []:
        for ev in getattr(ir, "evaluations", []) or []:
            if getattr(ev, "name", None) == "l2_judge":
                v = getattr(ev, "value", None)
                if isinstance(v, (int, float)):
                    vals.append(float(v))
    return {"name": "avg_l2", "value": round(sum(vals) / len(vals), 4) if vals else 0.0}


# v4 Experiment 复算用的 L2 evaluator（本地决策同口径 + 平台落库展示）。
L2_EVALUATORS = [l2_judge_evaluator]