"""Phase 24: PlanBenchmarkHarness — 全链路基准测试.

自动化基准测试覆盖 Phase 19/20/21/22/23 全部核心能力:

  输入: complexity_level (L1/L2/L3/L4) + user_query + 可选 manifest 覆盖
  执行:
    1. 初始化 Settings (开启 Phase 18-24 开关)
    2. 构造 build_plan_from_query → DagPlan (unified_orchestrator.planner_node)
    3. Phase 19 PlanCompiler 四校验 + 三优化
    4. Phase 22 PlanTree 从 DagPlan 构建
    5. Phase 23 CostBudgetAllocator Wave 预算
    6. Phase 21 CapabilityAwareReplanner 匹配候选
  输出: PlanBenchmarkReport — 完整 JSON 报告

Settings: plan_benchmark_harness_enabled=False (默认).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger


ComplexityLevel = Literal["L1", "L2", "L3", "L4"]


@dataclass
class PlanCompilerBenchmark:
    """Phase 24 A: PlanCompiler 单测结果."""
    validated: bool = False
    total_errors: int = 0
    total_warnings: int = 0
    topology_valid: bool = False
    capability_valid: bool = False
    causal_valid: bool = False
    security_valid: bool = False
    optimized_waves: int = 0
    estimated_total_waves: int = 0
    total_cost_usd: float = 0.0
    estimated_total_latency_ms: float = 0.0
    elapsed_ms: float = 0.0


@dataclass
class CapabilityMatchBenchmark:
    """Phase 24 B: CapabilityAwareReplanner 匹配结果统计."""
    total_candidates: int = 0
    exact_spec_count: int = 0
    fuzzy_spec_count: int = 0
    semantic_fallback_count: int = 0
    top_3_slugs: list[str] = field(default_factory=list)


@dataclass
class PlanBenchmarkReport:
    """Phase 24: 完整基准测试报告."""
    complexity_level: str = ""
    dag_node_count: int = 0
    dag_wave_count: int = 0
    plan_tree_depth: int = 0
    plan_tree_leaf_count: int = 0
    compiler: PlanCompilerBenchmark = field(default_factory=PlanCompilerBenchmark)
    capability_matches: CapabilityMatchBenchmark = field(default_factory=CapabilityMatchBenchmark)
    overall_pass: bool = False
    elapsed_ms: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)

    def to_json(self, indent: int = 2) -> str:
        def _serialize(obj: Any) -> Any:
            if hasattr(obj, "__dataclass_fields__"):
                return {k: _serialize(v) for k, v in obj.__dict__.items()}
            if isinstance(obj, (list, tuple)):
                return [_serialize(i) for i in obj]
            return obj
        return json.dumps(_serialize(self), indent=indent, default=str, ensure_ascii=False)


class PlanBenchmarkHarness:
    """Phase 24: 全链路基准测试主入口."""

    def run(
        self,
        *,
        user_query: str,
        complexity_level: ComplexityLevel = "L2",
        node_overrides: dict[str, dict[str, Any]] | None = None,
    ) -> PlanBenchmarkReport:
        """Phase 24: 单次全链路基准."""
        t0 = time.time()
        report = PlanBenchmarkReport(complexity_level=complexity_level)

        dag_plan = self._build_dag_plan(user_query, complexity_level, node_overrides)
        if dag_plan is None:
            report.overall_pass = False
            report.details["error"] = "dag_plan build failed"
            report.elapsed_ms = (time.time() - t0) * 1000
            return report

        nodes = getattr(dag_plan, "nodes", []) or []
        report.dag_node_count = len(nodes)
        report.dag_wave_count = len(getattr(dag_plan, "waves", []) or [])

        tree = self._build_plan_tree(dag_plan)
        report.plan_tree_depth = getattr(tree, "depth", 0)
        report.plan_tree_leaf_count = len(getattr(tree, "leaf_plan_ids", []) or [])

        compiler_result = self._run_plan_compiler(dag_plan)
        report.compiler = compiler_result

        cap_match = self._run_capability_matcher(nodes)
        report.capability_matches = cap_match

        report.overall_pass = (
            compiler_result.validated
            and report.dag_node_count > 0
            and report.plan_tree_depth <= 5
        )
        report.elapsed_ms = (time.time() - t0) * 1000

        logger.info(
            "PlanBenchmark: complexity=%s pass=%s nodes=%d waves=%d compiler_errors=%d elapsed=%.1fms",
            complexity_level, report.overall_pass, report.dag_node_count,
            report.dag_wave_count, compiler_result.total_errors, report.elapsed_ms,
        )
        return report

    def _build_dag_plan(
        self,
        user_query: str,
        complexity: str,
        overrides: dict[str, dict[str, Any]] | None = None,
    ) -> Any | None:
        try:
            try:
                from agentportcore.engine.application.use_cases.dag_plan import build_plan_from_query
                plan = build_plan_from_query(
                    complexity_level=complexity,
                    plan_type="dag",
                    primary_agent="ChatbotAgent",
                )
            except Exception:
                plan = None
            if plan is None:
                return None

            if overrides:
                nodes = getattr(plan, "nodes", []) or []
                for n in nodes:
                    nid = getattr(n, "node_id", "")
                    if nid in overrides:
                        for k, v in overrides[nid].items():
                            setattr(n, k, v)
            return plan
        except Exception as exc:
            logger.debug("PlanBenchmark dag_plan build failed: %s", exc)
            return None


