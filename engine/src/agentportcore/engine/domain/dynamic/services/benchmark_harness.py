"""Phase 24: PlanBenchmarkHarness — 全链路基准测试.

自动化基准测试覆盖 Phase 19/20/21/22/23 全部核心能力:

  输入: complexity_level (L1/L2/L3/L4) + user_query + 可选 manifest 覆盖
  执行:
    1. 初始化 Settings (开启 Phase 18-24 开关)
    2. 构造 DagPlanBuilderV2 → DagPlan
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
            from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
            builder = DagPlanBuilderV2()
            plan = builder.build(user_query, complexity_level=complexity)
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

    def _build_plan_tree(self, dag_plan: Any) -> Any:
        try:
            from agentportcore.engine.domain.entities.plan_tree import PlanTree
            return PlanTree.from_dag_plan(dag_plan)
        except Exception as exc:
            logger.debug("PlanBenchmark plan_tree build failed: %s", exc)
            return None

    def _run_plan_compiler(self, dag_plan: Any) -> PlanCompilerBenchmark:
        t0 = time.time()
        bench = PlanCompilerBenchmark()
        try:
            from agentportcore.engine.domain.dynamic.services.plan_compiler import PlanCompiler
            compiler = PlanCompiler()
            result = compiler.compile(dag_plan, strict_mode=True)

            bench.validated = result.validated
            bench.total_errors = result.total_errors
            bench.total_warnings = result.total_warnings
            bench.topology_valid = result.topology_valid
            bench.capability_valid = result.capability_valid
            bench.causal_valid = result.causal_valid
            bench.security_valid = result.security_valid
            bench.optimized_waves = result.optimized_waves
            bench.estimated_total_waves = result.estimated_total_waves
            bench.total_cost_usd = result.total_cost_usd
            bench.estimated_total_latency_ms = result.estimated_total_latency_ms
        except Exception as exc:
            bench.total_errors += 1
            logger.debug("PlanBenchmark compiler run failed: %s", exc)
        bench.elapsed_ms = (time.time() - t0) * 1000
        return bench

    def _run_capability_matcher(self, nodes: list[Any]) -> CapabilityMatchBenchmark:
        bench = CapabilityMatchBenchmark()
        try:
            from agentportcore.engine.domain.dynamic.services.capability_aware_replanner import (
                CapabilityAwareReplanner,
            )
            replanner = CapabilityAwareReplanner()
            top_slugs: list[str] = []
            for n in nodes:
                cap_key = getattr(n, "required_capability", None) or getattr(n, "task_type", "")
                if not cap_key:
                    continue
                results = replanner.find_candidates(cap_key)
                bench.total_candidates += len(results)
                for r in results:
                    if r.match_type == "exact_spec":
                        bench.exact_spec_count += 1
                    elif r.match_type == "fuzzy_spec":
                        bench.fuzzy_spec_count += 1
                    elif r.match_type == "semantic_fallback":
                        bench.semantic_fallback_count += 1
                    if r.candidate_slug and r.candidate_slug not in top_slugs:
                        top_slugs.append(r.candidate_slug)
                if len(top_slugs) >= 3:
                    break
            bench.top_3_slugs = top_slugs[:3]
        except Exception as exc:
            logger.debug("PlanBenchmark capability matcher failed: %s", exc)
        return bench

    def run_suite(
        self,
        queries: dict[ComplexityLevel, str] | None = None,
    ) -> list[PlanBenchmarkReport]:
        """Phase 24: 全复杂度等级基准套件."""
        if queries is None:
            queries = {
                "L1": "分析单个文件并提取结构化摘要",
                "L2": "多 Agent 协作: 调研 → 分析 → 报告",
                "L3": "复杂研究任务: 调研团队 + 分析团队 + 报告团队协作",
                "L4": "端到端产品研发: PRD → 架构 → 开发 → 测试 → 发布",
            }
        reports: list[PlanBenchmarkReport] = []
        for complexity, query in queries.items():
            reports.append(self.run(user_query=query, complexity_level=complexity))
        return reports

def cli_main():
    """Phase 24: PlanBenchmarkHarness CLI 入口."""
    import argparse
    import json
    import sys
    import dataclasses

    parser = argparse.ArgumentParser(description='AgentPortCore Phase 18-24 Benchmark Harness')
    parser.add_argument('--complexity', choices=['L1','L2','L3','L4'], default=None)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()

    from agentportcore.engine.domain.dynamic.services.benchmark_harness import PlanBenchmarkHarness
    harness = PlanBenchmarkHarness()

    if args.complexity:
        results = [harness.run(user_query='benchmark', complexity_level=args.complexity)]
    else:
        results = harness.run_suite()

    if args.json:
        out = [dataclasses.asdict(r) for r in results]
        print(json.dumps(out, indent=2, default=str))
    else:
        for r in results:
            print()
            print("[%s] nodes=%d waves=%d pass=%s" % (
                r.complexity_level, r.dag_node_count, r.dag_wave_count, r.overall_pass
            ))
            c = r.compiler
            if c:
                print("  Compiler: valid=%s err=%d warn=%d waves=%d cost=$%.4f" % (
                    c.validated, c.total_errors, c.total_warnings,
                    c.optimized_waves, c.total_cost_usd,
                ))
            cap = r.capability_matches
            if cap:
                print("  CapMatch: candidates=%d exact=%d fuzzy=%d semantic=%d top=%s" % (
                    cap.total_candidates, cap.exact_spec_count, cap.fuzzy_spec_count,
                    cap.semantic_fallback_count, cap.top_3_slugs[:3],
                ))
            print("  PlanTree: depth=%d leafs=%d" % (r.plan_tree_depth, r.plan_tree_leaf_count))
            print("  Elapsed: %.1fms" % r.elapsed_ms)
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(cli_main())
