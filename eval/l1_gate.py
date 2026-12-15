"""L1 本地确定性硬门禁（第一层）。

零 LLM、零网络、零外部服务依赖：DAG 拓扑差分 / AST 测试存在性 / 协议契约自洽。

本模块是 L1 校验的单一事实来源，同时服务两条链路，确保口径一致、不双轨：

  * 离线门禁：``run_l1_gate_offline(items)`` 对本地 jsonl 样本批量先算，
    永远能产出 ``overall_pass`` 判定并阻断 CI，不依赖平台是否可用。
  * 统一测量复算：``L1_EVALUATORS`` 中的 ``l1_code_evaluator`` 作为
    Langfuse v4 Experiment 的 code evaluator 并入同一 run 落库展示，
    内部复用与离线完全相同的 ``run_l1_for_sample`` 核心函数。

门禁结论始终以**本地离线先算**为准，v4 落库失败不影响门禁结论。
"""

from __future__ import annotations

import ast
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# ── 单样本 L1 结果 ────────────────────────────────────────────────────────


@dataclass
class L1Result:
    sample_id: str
    passed: bool
    score: float
    details: dict[str, Any] = field(default_factory=dict)
    subchecks: list[dict[str, Any]] = field(default_factory=list)


# ── AST 测试存在性扫描（带缓存，避免重复解析 tests/） ──────────────────────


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


_CHECKER = TestPresenceChecker(PROJECT_ROOT)


def reset_checker() -> None:
    """重置测试扫描缓存（供测试/配置变更后使用）。"""
    global _CHECKER
    _CHECKER = TestPresenceChecker(PROJECT_ROOT)


# ── 样本字段适配（兼容 EvalSample dict 与 v4 item kwargs） ─────────────────


def _field(item: dict[str, Any], *names: str, default: Any = None) -> Any:
    for n in names:
        if n in item and item[n] is not None:
            return item[n]
    return default


def _sample_view(item: dict[str, Any]) -> dict[str, Any]:
    """把本地 jsonl 条目或 v4 条目归一化为统一视图。"""
    metadata = dict(item.get("metadata") or {})
    expected = dict(item.get("expected") or item.get("expected_output") or {})
    tags = list(item.get("tags") or metadata.get("tags") or [])
    return {
        "sample_id": str(item.get("sample_id") or metadata.get("sample_id") or item.get("id") or ""),
        "tags": tags,
        "metadata": metadata,
        "expected": expected,
    }


# ── L1 子项：单样本打分 ────────────────────────────────────────────────────


def _check_trace(view: dict[str, Any]) -> dict[str, Any] | None:
    meta = view["metadata"]
    exp = view["expected"]
    trace_id = _field(meta, "trace_id") or _field(exp, "trace_id")
    if not trace_id:
        return None
    from eval.diff_engine import evaluate_trace, load_golden_traces

    traces = {t.trace_id: t for t in load_golden_traces()}
    trace = traces.get(trace_id)
    if trace is None:
        return {
            "name": "dag_trace_diff",
            "passed": False,
            "score": 0.0,
            "details": {"trace_id": trace_id, "reason": "golden trace not found"},
        }
    diff = evaluate_trace(trace)
    bench = diff.details.get("benchmark_report") or {}
    return {
        "name": "dag_trace_diff",
        "passed": bool(diff.passed),
        "score": float(diff.score),
        "details": {
            "node_coverage": diff.node_coverage,
            "wave_count_diff": diff.wave_count_diff,
            "node_count_diff": diff.node_count_diff,
            "benchmark": {
                "dag_node_count": bench.get("dag_node_count"),
                "dag_wave_count": bench.get("dag_wave_count"),
                "overall_pass": bench.get("overall_pass"),
            },
        },
    }


def _check_test(view: dict[str, Any]) -> dict[str, Any] | None:
    meta = view["metadata"]
    exp = view["expected"]
    test_path = _field(meta, "test_path") or _field(exp, "test_path", default="")
    test_func = _field(meta, "test_func") or _field(exp, "test_func", default="")
    if not test_func:
        return None
    ok = _CHECKER.check(str(test_path), str(test_func))
    return {
        "name": "ast_test_presence",
        "passed": bool(ok),
        "score": 1.0 if ok else 0.0,
        "details": {"test_path": test_path, "test_func": test_func},
    }


def _check_protocol(view: dict[str, Any]) -> dict[str, Any] | None:
    exp = view["expected"]
    fields = exp.get("required_response_fields") or []
    status = exp.get("expected_status")
    if not fields and status is None:
        return None
    ok = bool(fields) and status is not None
    return {
        "name": "protocol_contract",
        "passed": bool(ok),
        "score": 1.0 if ok else 0.0,
        "details": {"protocol": exp.get("protocol"), "fields_count": len(list(fields))},
    }


_SUBCHECK_REGISTRY = {
    "dag_trace_diff": _check_trace,
    "ast_test_presence": _check_test,
    "protocol_contract": _check_protocol,
}


def _subchecks_for_tags(tags: list[str]) -> list[str]:
    """根据样本标签确定应跑的 L1 子项（与 runner 口径一致）。"""
    out: list[str] = []
    if "source:trace" in tags:
        out.append("dag_trace_diff")
    if "source:from_tests" in tags:
        out.append("ast_test_presence")
    if "source:protocol_contract" in tags:
        out.append("protocol_contract")
    return out


def run_l1_for_sample(item: dict[str, Any]) -> L1Result:
    """对单个样本跑全部适用的 L1 确定性子项，返回聚合结果。

    无适用子项（unclassified）视为通过但不计分，与现有 runner 的 skipped 行为一致，
    避免因数据集组织变化误阻断。
    """
    view = _sample_view(item)
    sub_names = _subchecks_for_tags(view["tags"])
    subchecks: list[dict[str, Any]] = []
    for name in sub_names:
        fn = _SUBCHECK_REGISTRY.get(name)
        if fn is None:
            continue
        res = fn(view)
        if res is not None:
            subchecks.append(res)
    if not subchecks:
        return L1Result(
            sample_id=view["sample_id"],
            passed=True,
            score=1.0,
            details={"reason": "unclassified l1 sample, skipped"},
            subchecks=[],
        )
    scored = [s for s in subchecks if s["score"] is not None]
    avg = round(sum(float(s["score"]) for s in scored) / len(scored), 4) if scored else 0.0
    passed = all(bool(s["passed"]) for s in subchecks)
    return L1Result(
        sample_id=view["sample_id"],
        passed=passed,
        score=avg,
        details={"subchecks": [s["name"] for s in subchecks]},
        subchecks=subchecks,
    )


# ── 离线门禁（批量，永远能产出门禁结论） ───────────────────────────────────


def run_l1_gate_offline(items: list[dict[str, Any]]) -> dict[str, Any]:
    """第一层：离线批量跑 L1，零外部依赖，返回门禁摘要。

    返回结构：
      {
        "total": int, "evaluated": int, "fail_count": int,
        "avg": float, "zero_fail": bool,
        "results": [{"sample_id","passed","score","details"}, ...],
        "failures": [{"sample_id","score","details"}, ...],
        "duration_s": float,
      }
    """
    t0 = time.time()
    results = [run_l1_for_sample(it) for it in items]
    evaluated = [r for r in results if r.subchecks]
    fail_count = sum(1 for r in evaluated if not r.passed)
    avg = round(sum(r.score for r in evaluated) / len(evaluated), 4) if evaluated else 1.0
    failures = [
        {"sample_id": r.sample_id, "score": r.score, "details": r.details}
        for r in evaluated
        if not r.passed
    ]
    return {
        "total": len(results),
        "evaluated": len(evaluated),
        "fail_count": fail_count,
        "avg": avg,
        "zero_fail": fail_count == 0,
        "results": [
            {"sample_id": r.sample_id, "passed": r.passed, "score": r.score, "details": r.details}
            for r in results
        ],
        "failures": failures,
        "duration_s": round(time.time() - t0, 3),
    }


# ── v4 Experiment 复用：code evaluator（与离线同口径复算落库） ─────────────


def l1_code_evaluator(
    *,
    input: Any = None,
    output: Any = None,
    expected_output: Any = None,
    metadata: Any = None,
    **_kwargs: Any,
) -> dict[str, Any] | None:
    """Langfuse v4 item-level code evaluator：复用 ``run_l1_for_sample`` 复算 L1。

    返回 Evaluation dict（``{"name","value","comment","metadata"}``）；
    样本无适用 L1 子项时返回 ``None``（SKIPPED，不写入该条分数）。
    与离线门禁共享同一核心函数，保证线上线下口径一致。
    """
    item = {
        "input": input,
        "expected_output": expected_output,
        "metadata": metadata or {},
    }
    result = run_l1_for_sample(item)
    if not result.subchecks:
        return None
    return {
        "name": "l1_deterministic",
        "value": result.score,
        "comment": "passed" if result.passed else "failed",
        "metadata": {
            "passed": result.passed,
            "subchecks": [s["name"] for s in result.subchecks],
            "details": result.details,
        },
    }


def latency_evaluator(
    *,
    input: Any = None,
    output: Any = None,
    expected_output: Any = None,
    **_kwargs: Any,
) -> dict[str, Any] | None:
    """确定性延迟分（越快分越高，60s 归一化）。无延迟数据时 SKIPPED。

    客观指标由 Langfuse trace 原生采集；本地仅设阈值，不自研埋点采集。
    此 evaluator 仅读取 task output 中携带的 latency_seconds。
    """
    duration: float | None = None
    if isinstance(output, dict):
        raw = output.get("latency_seconds")
        if raw is not None:
            try:
                duration = float(raw)
            except (TypeError, ValueError):
                duration = None
    if duration is None:
        return None
    return {
        "name": "latency",
        "value": max(0.0, round(1.0 - duration / 60.0, 4)),
    }


# v4 Experiment 复算用的确定性 evaluator 列表（L1 门禁同口径 + 客观延迟）。
L1_EVALUATORS = [l1_code_evaluator, latency_evaluator]


# ── run_evaluators：实验级聚合（下沉到 v4 由平台算，本地仅取分做决策） ────


def aggregate_l1_score(*, item_results: Any = None, **_kwargs: Any) -> dict[str, Any]:
    """v4 run-level evaluator：聚合 L1 确定性分，返回实验级均分。"""
    vals: list[float] = []
    for ir in getattr(item_results, "__iter__", lambda: [])() or []:
        for ev in getattr(ir, "evaluations", []) or []:
            if getattr(ev, "name", None) == "l1_deterministic":
                v = getattr(ev, "value", None)
                if isinstance(v, (int, float)):
                    vals.append(float(v))
    return {"name": "avg_l1", "value": round(sum(vals) / len(vals), 4) if vals else 0.0}
