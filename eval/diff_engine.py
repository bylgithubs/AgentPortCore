"""L1 Checkpoint 黄金轨迹差分：engine 侧 harness。

纯 DAG 差分算法（``diff_traces`` / ``GoldenTrace`` / ``TraceDiffResult``）
的单一事实来源已迁入 ``agentportcore.evaluation.metrics.custom.dag_structure_diff``；
本模块仅保留与 engine ``build_plan_from_query`` / ``PlanBenchmarkHarness``
耦合的轨迹生成与加载逻辑。
"""

from __future__ import annotations

import json
import os
from typing import Any

from agentportcore.evaluation.metrics.custom.dag_structure_diff import (
    GoldenTrace,
    TraceDiffResult,
    diff_traces,
)

from eval import DATASETS_DIR

GOLDEN_TRACE_DIR = os.path.join(DATASETS_DIR, "l1", "traces")


def plan_to_trace(
    *,
    trace_id: str,
    query: str,
    complexity_level: str,
    primary_agent: str,
    sub_agents: list[str] | None = None,
    need_verify: bool = False,
) -> GoldenTrace:
    from agentportcore.engine.application.use_cases.dag_plan import build_plan_from_query

    plan = build_plan_from_query(
        complexity_level=complexity_level,
        plan_type="dag",
        primary_agent=primary_agent,
        sub_agents=sub_agents,
        need_verify=need_verify,
    )
    nodes = getattr(plan, "nodes", []) or []
    node_ids = [getattr(n, "node_id", "") for n in nodes]
    waves = [list(w) for w in (getattr(plan, "waves", []) or [])]
    agents = sorted({getattr(n, "agent_slug", "") for n in nodes if getattr(n, "agent_slug", "")})
    return GoldenTrace(
        trace_id=trace_id,
        query=query,
        complexity_level=complexity_level,
        primary_agent=primary_agent,
        sub_agents=list(sub_agents or []),
        node_ids=node_ids,
        waves=waves,
        node_count=len(node_ids),
        wave_count=len(waves),
        agents=agents,
        metadata={"need_verify": need_verify, "source": "build_plan_from_query"},
    )


def _build_benchmark_report(golden: GoldenTrace, current: GoldenTrace, passed: bool) -> dict[str, Any]:
    if os.environ.get("EVAL_USE_HARNESS") == "1":
        try:
            from agentportcore.engine.domain.dynamic.services.benchmark_harness import PlanBenchmarkHarness

            report = PlanBenchmarkHarness().run(
                user_query=golden.query,
                complexity_level=golden.complexity_level,  # type: ignore[arg-type]
            )
            return json.loads(report.to_json())
        except Exception:
            pass
    from agentportcore.engine.domain.dynamic.services.benchmark_harness import PlanBenchmarkReport

    report = PlanBenchmarkReport(
        complexity_level=golden.complexity_level,
        dag_node_count=current.node_count,
        dag_wave_count=current.wave_count,
        overall_pass=passed,
    )
    return json.loads(report.to_json())


def evaluate_trace(golden: GoldenTrace, *, include_benchmark: bool = True) -> TraceDiffResult:
    current = plan_to_trace(
        trace_id=golden.trace_id,
        query=golden.query,
        complexity_level=golden.complexity_level,
        primary_agent=golden.primary_agent,
        sub_agents=golden.sub_agents,
        need_verify=golden.metadata.get("need_verify", False),
    )
    result = diff_traces(golden, current)
    if include_benchmark:
        result.details["benchmark_report"] = _build_benchmark_report(golden, current, result.passed)
    return result


def load_golden_traces(trace_dir: str | None = None) -> list[GoldenTrace]:
    base = trace_dir or GOLDEN_TRACE_DIR
    out: list[GoldenTrace] = []
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(base, name), encoding="utf-8") as f:
            out.append(GoldenTrace.from_dict(json.load(f)))
    return out


def save_golden_trace(trace: GoldenTrace, trace_dir: str | None = None) -> str:
    base = trace_dir or GOLDEN_TRACE_DIR
    os.makedirs(base, exist_ok=True)
    path = os.path.join(base, f"{trace.trace_id}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(trace.to_dict(), f, ensure_ascii=False, indent=2, sort_keys=True)
    return path
