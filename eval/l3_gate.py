"""L3 人工评审基线测量（第三层）。单一事实来源，同时服务两条链路，口径一致、不双轨：

  * 本地决策：``run_l3_gate_offline(items)`` 对 L3 样本批量先算：golden 样本取预置
    ``expected_score`` / ``expected_passed``，故障注入样本走 ``fault_injector``
    确定性判定（零 LLM、零外部依赖），永远能产出门禁结论，不依赖平台是否可用。
  * 统一测量复算：``l3_golden_evaluator`` / ``l3_fault_evaluator`` 作为 Langfuse v4
    Experiment 的 item-level code evaluator 并入同一 run 落库展示，内部复用与离线
    完全相同的 ``score_l3_sample`` 核心函数，保证线上线下口径一致。

与 L1/L2 对称：本地函数为唯一权威，平台注册版本由 CI 同步生成并校验哈希，
禁止在平台 UI 直接修改业务逻辑。L3 全量由 v4 平台统一测量落库，本地仅取分做
阈值决策（见 ``eval/scripts/run_experiment.py``）。
"""

from __future__ import annotations

import time
from typing import Any

DEFAULT_THRESHOLD = 0.9
FAULT_TAG = "suite:fault_injection"


# ── 样本视图（兼容 EvalSample dict 与 v4 item kwargs） ─────────────────────


def _sample_view(item: dict[str, Any]) -> dict[str, Any]:
    metadata = dict(item.get("metadata") or {})
    expected = dict(item.get("expected") or item.get("expected_output") or {})
    tags = list(item.get("tags") or metadata.get("tags") or [])
    level = metadata.get("level") or item.get("level")
    return {
        "sample_id": str(item.get("sample_id") or metadata.get("sample_id") or item.get("id") or ""),
        "tags": tags,
        "level": level,
        "threshold": float(item.get("threshold", metadata.get("threshold", DEFAULT_THRESHOLD))),
        "expected": expected,
    }


def is_l3_sample(item: dict[str, Any]) -> bool:
    """是否为 L3 样本（按 metadata.level 或故障套件标签判定）。"""
    view = _sample_view(item)
    return view["level"] == "l3" or FAULT_TAG in view["tags"]


# ── 单样本 L3 打分（golden / fault 两子项，确定性） ─────────────────────────


def _score_golden(view: dict[str, Any]) -> dict[str, Any]:
    exp = view["expected"]
    expected_score = float(exp.get("expected_score", 1.0))
    expected_passed = bool(exp.get("expected_passed", True))
    passed = expected_score >= view["threshold"] and expected_passed
    return {
        "score": round(expected_score, 4),
        "passed": bool(passed),
        "threshold": view["threshold"],
        "details": {"reviewer": "golden_baseline", "rubric": exp.get("rubric", [])},
    }


def _score_fault(view: dict[str, Any]) -> dict[str, Any]:
    from eval.fault_injector import SUPPORTED_FAULTS

    exp = view["expected"]
    fault_type = (exp.get("fault_type") or "").strip().lower()
    recovery = (exp.get("expected_recovery") or "").lower()
    keywords = SUPPORTED_FAULTS.get(fault_type)
    if not keywords:
        return {
            "score": 0.0,
            "passed": False,
            "threshold": view["threshold"],
            "details": {"reason": f"unsupported fault_type: {fault_type!r}", "fault_type": fault_type},
        }
    if not recovery:
        return {
            "score": 0.0,
            "passed": False,
            "threshold": view["threshold"],
            "details": {"reason": "missing expected_recovery", "fault_type": fault_type},
        }
    hit = [k for k in keywords if k in recovery]
    expected_score = float(exp.get("expected_score", 1.0))
    expected_passed = bool(exp.get("expected_passed", True))
    score = expected_score if hit else 0.0
    passed = bool(hit) and expected_passed and score >= view["threshold"]
    return {
        "score": round(score, 4),
        "passed": passed,
        "threshold": view["threshold"],
        "details": {
            "fault_type": fault_type,
            "recovery_keywords_hit": hit,
            "rubric": exp.get("rubric", []),
        },
    }


def score_l3_sample(item: dict[str, Any]) -> dict[str, Any]:
    """对单个 L3 样本打分，返回 ``{kind, score, passed, threshold, details}``。

    与历史口径完全一致：``suite:fault_injection`` 标签样本
    走故障注入确定性判定，其余 golden 样本取预置期望分。
    """
    view = _sample_view(item)
    if FAULT_TAG in view["tags"]:
        return {"kind": "fault", **_score_fault(view)}
    return {"kind": "golden", **_score_golden(view)}


# ── 离线批量（永远能产出 L3 均分，供本地决策 / 数据集校验） ──────────────────


def run_l3_gate_offline(items: list[dict[str, Any]]) -> dict[str, Any]:
    """批量跑 L3（仅对 L3 样本打分），返回与 ``run_l1/l2_gate_offline`` 对称的摘要。"""
    t0 = time.time()
    l3_items = [it for it in items if is_l3_sample(it)]
    results = [score_l3_sample(it) for it in l3_items]
    fail_count = sum(1 for r in results if not r["passed"])
    avg = round(sum(r["score"] for r in results) / len(results), 4) if results else 1.0
    failures = [
        {"sample_id": _sample_view(it)["sample_id"], "score": r["score"], "details": r["details"]}
        for it, r in zip(l3_items, results)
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
            for it, r in zip(l3_items, results)
        ],
        "failures": failures,
        "duration_s": round(time.time() - t0, 3),
    }


# ── v4 Experiment 复用：item-level code evaluator（与本地同口径复算落库） ────


def _l3_evaluation(name: str, view: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "value": result["score"],
        "comment": "passed" if result["passed"] else "failed",
        "metadata": {
            "passed": result["passed"],
            "threshold": result["threshold"],
            "kind": result["kind"],
            **result["details"],
        },
    }


def l3_golden_evaluator(
    *,
    input: Any = None,
    output: Any = None,
    expected_output: Any = None,
    metadata: Any = None,
    **_kwargs: Any,
) -> dict[str, Any] | None:
    """Langfuse v4 item-level code evaluator：复用 ``score_l3_sample`` 复算 L3 golden。

    仅对非故障注入的 L3 样本打分，其余返回 ``None``（SKIPPED）。
    """
    md = metadata or {}
    item = {"input": input, "expected_output": expected_output, "metadata": md}
    view = _sample_view(item)
    if FAULT_TAG in view["tags"] or view["level"] != "l3":
        return None
    return _l3_evaluation("l3_golden", view, score_l3_sample(item))


def l3_fault_evaluator(
    *,
    input: Any = None,
    output: Any = None,
    expected_output: Any = None,
    metadata: Any = None,
    **_kwargs: Any,
) -> dict[str, Any] | None:
    """Langfuse v4 item-level code evaluator：复用 ``score_l3_sample`` 复算 L3 故障注入。

    仅对 ``suite:fault_injection`` 标签样本打分，其余返回 ``None``（SKIPPED）。
    """
    md = metadata or {}
    item = {"input": input, "expected_output": expected_output, "metadata": md}
    view = _sample_view(item)
    if FAULT_TAG not in view["tags"]:
        return None
    return _l3_evaluation("l3_fault", view, score_l3_sample(item))


# v4 Experiment 复算用的 L3 evaluator（本地决策同口径 + 平台落库展示）。
L3_EVALUATORS = [l3_golden_evaluator, l3_fault_evaluator]


# ── run_evaluators：实验级聚合（下沉到 v4 由平台算，本地仅取分做决策） ──────


def aggregate_l3_score(*, item_results: Any = None, **_kwargs: Any) -> dict[str, Any]:
    """v4 run-level evaluator：聚合 L3（golden + fault）分，返回实验级均分。"""
    vals: list[float] = []
    for ir in getattr(item_results, "__iter__", lambda: [])() or []:
        for ev in getattr(ir, "evaluations", []) or []:
            if getattr(ev, "name", None) in ("l3_golden", "l3_fault"):
                v = getattr(ev, "value", None)
                if isinstance(v, (int, float)):
                    vals.append(float(v))
    return {"name": "avg_l3", "value": round(sum(vals) / len(vals), 4) if vals else 0.0}
