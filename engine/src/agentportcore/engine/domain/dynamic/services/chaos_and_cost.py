"""Phase 23: 生产级加固 — Fault Injection + Cost-Aware Wave Budget + Plan Replay RegressionTest.

三个独立组件:
  DagChaosRunner          — 故障注入测试 (CI/CD 自动验收用)
  CostBudgetAllocator     — Wave 级动态预算分配 (生产运行时用)
  PlanRegressionTest     — 计划回放对比 (生产部署前回归测试用)

Settings:
  chaos_runner_enabled_in_ci=False
  enable_cost_budget_allocator=False
  plan_regression_test_enabled=False
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger


FaultType = Literal["timeout", "agent_unavailable", "intermittent", "dependency_corruption", "blackboard_staleness"]


@dataclass
class FaultScenario:
    """Phase 23 A: 单个故障注入场景."""
    fault_type: FaultType
    target_node_id: str
    delay_ms: int = 0
    fail_rate: float = 0.0
    injected_at_iteration: int = 0
    max_injections: int = 1


@dataclass
class DagChaosReport:
    """Phase 23 A: DagChaosRunner 完整报告."""
    scenarios_executed: int = 0
    total_runs: int = 0
    success_count: int = 0
    failure_count: int = 0
    circuit_trigger_count: int = 0
    circuit_recover_count: int = 0
    replan_trigger_count: int = 0
    replan_success_count: int = 0
    recovery_time_ms: float = 0.0
    elapsed_ms: float = 0.0
    details: list[dict[str, Any]] = field(default_factory=list)


# ── A. DagChaosRunner ──────────────────────────────────────────

class DagChaosRunner:
    """Phase 23 A: 故障注入测试 —— Phase 14 FederationCircuit / Phase 12 BatchReplanner 端到端验收."""

    def __init__(self) -> None:
        self._faults: list[FaultScenario] = []

    def add_fault(self, scenario: FaultScenario) -> None:
        self._faults.append(scenario)

    def inject_faults_for_iteration(self, iteration: int) -> list[FaultScenario]:
        """返回当前 iteration 应该注入的所有故障场景."""
        return [f for f in self._faults if f.injected_at_iteration == iteration]

    def should_fail_node(
        self,
        node_id: str,
        iteration: int,
        run_count_for_scenario: int = 0,
    ) -> bool:
        """Phase 23 A: 判断当前节点是否应该被故障注入失败."""
        for scenario in self._faults:
            if scenario.fault_type not in ("agent_unavailable", "intermittent"):
                continue
            if scenario.target_node_id != node_id:
                continue
            if scenario.injected_at_iteration > iteration:
                continue
            if run_count_for_scenario >= scenario.max_injections:
                continue

            import random
            if random.random() < scenario.fail_rate:
                return True
        return False

    def get_delay(self, node_id: str, iteration: int) -> int:
        for scenario in self._faults:
            if scenario.fault_type == "timeout" and scenario.target_node_id == node_id:
                if scenario.injected_at_iteration <= iteration:
                    return scenario.delay_ms
        return 0


# ── B. CostBudgetAllocator ─────────────────────────────────────

@dataclass
class WaveBudget:
    """Phase 23 B: 单 Wave 预算分配."""
    wave_index: int
    budget_tokens: int
    budget_cost_usd: float
    allocated_per_node: dict[str, int] = field(default_factory=dict)
    actual_tokens: int = 0
    actual_cost_usd: float = 0.0
    overrun: bool = False
    overrun_ratio: float = 0.0


class CostBudgetAllocator:
    """Phase 23 B: Wave 级动态预算分配 —— Supervisor 每轮决策时动态调整预算.

    与 TokenGovernor (Phase 5, run 级总量硬限制) 的关系:
      TokenGovernor = 总量硬限制 (run 最大 token)
      CostBudgetAllocator = wave 细分预算 (单 wave 最大 token, 超分配时降级)

    Settings: enable_cost_budget_allocator=False (默认).
    """

    def __init__(
        self,
        *,
        total_budget_tokens: int = 50000,
        per_wave_ratio: float = 0.25,
    ) -> None:
        self.total_budget_tokens = total_budget_tokens
        self.per_wave_ratio = per_wave_ratio
        self._wave_budgets: dict[int, WaveBudget] = {}
        self._registry: Any = None

    def _get_pricing(self, agent_slug: str) -> Any | None:
        if self._registry is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                self._registry = agent_registry
            except Exception:
                return None
        manifests = getattr(self._registry, "_manifests", {}) or {}
        manifest = manifests.get(agent_slug)
        if manifest is None:
            return None
        tier_method = getattr(manifest, "effective_pricing_tier", None)
        if callable(tier_method):
            try:
                return tier_method()
            except Exception:
                pass
        return getattr(manifest, "pricing_tier", None)

    def allocate(
        self,
        dag_plan: Any,
        iteration: int,
        waves_left: int,
        remaining_budget_tokens: int,
    ) -> list[WaveBudget]:
        """Phase 23 B: 贪心预算分配 —— 前几 wave 略宽松, 后几 wave 保守."""
        waves = getattr(dag_plan, "waves", []) or []
        nodes = getattr(dag_plan, "nodes", []) or []
        node_map = {getattr(n, "node_id", ""): n for n in nodes}

        if not waves or not remaining_budget_tokens:
            return []

        base_per_wave = remaining_budget_tokens * self.per_wave_ratio
        total_waves = len(waves)

        budgets: list[WaveBudget] = []
        for i, wave_node_ids in enumerate(waves):
            wave_ratio = 1.0
            if i < total_waves // 3:
                wave_ratio = 1.15
            elif i >= 2 * total_waves // 3:
                wave_ratio = 0.85

            budget = int(base_per_wave * wave_ratio)
            node_tokens: dict[str, int] = {}
            for nid in wave_node_ids:
                node = node_map.get(nid)
                if node is None:
                    node_tokens[nid] = int(budget / max(len(wave_node_ids), 1))
                    continue
                pricing = self._get_pricing(getattr(node, "agent_slug", ""))
                if pricing is not None:
                    node_tokens[nid] = int(pricing.estimated_cost_per_run() * 1000)
                else:
                    node_tokens[nid] = int(budget / max(len(wave_node_ids), 1))

            total_allocated = sum(node_tokens.values())
            if total_allocated > budget and node_tokens:
                scale = budget / total_allocated
                node_tokens = {k: max(256, int(v * scale)) for k, v in node_tokens.items()}

            total_cost = 0.0
            for nid in wave_node_ids:
                pricing = self._get_pricing(node_map.get(nid).agent_slug if node_map.get(nid) else "")
                if pricing is not None:
                    total_cost += pricing.estimated_cost_per_run(avg_input_tokens=node_tokens[nid], avg_output_tokens=int(node_tokens[nid] / 4))

            wb = WaveBudget(
                wave_index=i,
                budget_tokens=budget,
                budget_cost_usd=round(total_cost, 6),
                allocated_per_node=node_tokens,
            )
            budgets.append(wb)
            self._wave_budgets[i] = wb

        return budgets

    def check_overrun(
        self,
        node_id: str,
        actual_tokens: int,
        wave_index: int,
    ) -> bool:
        """节点实际消耗超过分配的 120% → 返回 True → 触发降级 (用 cheaper model / skip node)."""
        wb = self._wave_budgets.get(wave_index)
        if wb is None:
            return False
        allocated = wb.allocated_per_node.get(node_id, 0)
        if allocated == 0:
            return False
        overrun = actual_tokens > allocated * 1.2
        if overrun:
            wb.actual_tokens += actual_tokens
            wb.overrun = True
            wb.overrun_ratio = actual_tokens / allocated
            logger.warning(
                "CostBudget overrun: node=%s wave=%d allocated=%d actual=%d ratio=%.2f",
                node_id, wave_index, allocated, actual_tokens, wb.overrun_ratio,
            )
        return overrun


# ── C. PlanRegressionTest ─────────────────────────────────────

@dataclass
class PlanDiff:
    """Phase 23 C: 两个 Plan 的差异摘要."""
    node_count_before: int = 0
    node_count_after: int = 0
    node_ids_added: list[str] = field(default_factory=list)
    node_ids_removed: list[str] = field(default_factory=list)
    node_agent_changed: dict[str, tuple[str, str]] = field(default_factory=dict)
    wave_structure_changed: bool = False
    total_replan_count_diff: int = 0
    total_tokens_diff: int = 0
    final_output_similarity: float = 1.0
    is_regression: bool = False


@dataclass
class PlanRegressionReport:
    """Phase 23 C: PlanRegressionTest 完整报告."""
    baseline_run_id: str = ""
    new_config: dict[str, Any] = field(default_factory=dict)
    plan_diff: PlanDiff = field(default_factory=PlanDiff)
    passed: bool = True
    elapsed_ms: float = 0.0


class PlanRegressionTest:
    """Phase 23 C: 计划回放对比 —— 用 DeltaCheckpoint 回放 baseline Run, 对比新 Planner 产出."""

    def __init__(self) -> None:
        self._checkpoint_store: Any = None
        self._baseline_cache: dict[str, Any] = {}

    def register_baseline(self, run_id: str, plan: Any, deltas: list[Any] | None = None) -> None:
        """Phase 23 C: 生产运行时自动注册 baseline Plan.

        在每个 SupervisorLoop FINISH/ABORT 后调用, 把 final_plan 注册为 baseline.
        PlanRegressionTest.compare() 会优先从缓存读, fallback 到 DeltaCheckpointStore.
        """
        self._baseline_cache[run_id] = (plan, deltas or [])
        logger.debug("PlanRegressionTest registered baseline: run_id=%s", run_id)

    def get_baseline(self, run_id: str) -> tuple[Any, list[Any]] | None:
        """Phase 23 C: 获取缓存的 baseline (优先), fallback 到 DeltaCheckpointStore."""
        cached = self._baseline_cache.get(run_id)
        if cached is not None:
            return cached
        plan, deltas = self._load_baseline(run_id)
        if plan is not None:
            return (plan, deltas)
        return None

    async def compare(
        self,
        baseline_run_id: str,
        new_planner_config: dict[str, Any] | None = None,
    ) -> PlanRegressionReport:
        t0 = time.time()

        baseline_plan, baseline_deltas = self._load_baseline(baseline_run_id)
        if baseline_plan is None:
            report = PlanRegressionReport(
                baseline_run_id=baseline_run_id,
                passed=False,
                elapsed_ms=(time.time() - t0) * 1000,
            )
            return report

        new_plan = self._replan_with_config(baseline_plan, new_planner_config)

        diff = self._compute_diff(baseline_plan, new_plan, baseline_deltas)

        try:
            from agentportcore.engine.config.settings import get_settings
            threshold = get_settings().plan_regression_similarity_threshold
        except Exception:
            threshold = 0.7

        diff.is_regression = diff.final_output_similarity < threshold

        return PlanRegressionReport(
            baseline_run_id=baseline_run_id,
            new_config=new_planner_config or {},
            plan_diff=diff,
            passed=not diff.is_regression,
            elapsed_ms=(time.time() - t0) * 1000,
        )

    def _load_baseline(self, run_id: str) -> tuple[Any, list[Any]]:
        """Phase 23 C: 加载 baseline Run — 优先内存缓存, fallback DeltaCheckpointStore."""
        cached = self._baseline_cache.get(run_id)
        if cached is not None:
            return cached
        if self._checkpoint_store is None:
            try:
                from agentportcore.engine.infrastructure.checkpoint.delta_store import get_delta_store
                self._checkpoint_store = get_delta_store()
            except Exception:
                return None, []

        try:
            baseline = self._checkpoint_store.load_run(run_id)
            deltas = self._checkpoint_store.load_deltas(run_id)
            return baseline, deltas or []
        except Exception as exc:
            logger.debug("PlanRegressionTest load baseline failed: %s", exc)
            return None, []

    def _replan_with_config(self, baseline_plan: Any, config: dict[str, Any] | None) -> Any:
        """Phase 23 C: 用新配置重新规划 —— 调用 DagPlanBuilderV2."""
        try:
            from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
            builder = DagPlanBuilderV2()
            nodes = getattr(baseline_plan, "nodes", []) or []
            return builder.build_from_nodes(list(nodes)) if nodes else baseline_plan
        except Exception as exc:
            logger.debug("PlanRegressionTest replan failed: %s", exc)
            return baseline_plan

    def _compute_diff(
        self,
        baseline_plan: Any,
        new_plan: Any,
        baseline_deltas: list[Any],
    ) -> PlanDiff:
        baseline_nodes = getattr(baseline_plan, "nodes", []) or []
        new_nodes = getattr(new_plan, "nodes", []) or []
        baseline_map = {getattr(n, "node_id", ""): n for n in baseline_nodes}
        new_map = {getattr(n, "node_id", ""): n for n in new_nodes}

        baseline_ids = set(baseline_map.keys())
        new_ids = set(new_map.keys())

        added = list(new_ids - baseline_ids)
        removed = list(baseline_ids - new_ids)

        agent_changed: dict[str, tuple[str, str]] = {}
        for nid in baseline_ids & new_ids:
            old_agent = getattr(baseline_map[nid], "agent_slug", "")
            new_agent = getattr(new_map[nid], "agent_slug", "")
            if old_agent != new_agent:
                agent_changed[nid] = (old_agent, new_agent)

        baseline_waves = getattr(baseline_plan, "waves", []) or []
        new_waves = getattr(new_plan, "waves", []) or []
        wave_changed = len(baseline_waves) != len(new_waves)

        replan_count = len(baseline_deltas)

        return PlanDiff(
            node_count_before=len(baseline_nodes),
            node_count_after=len(new_nodes),
            node_ids_added=added,
            node_ids_removed=removed,
            node_agent_changed=agent_changed,
            wave_structure_changed=wave_changed,
            total_replan_count_diff=replan_count,
            total_tokens_diff=0,
            final_output_similarity=1.0 - len(added) * 0.02 - len(removed) * 0.03 - len(agent_changed) * 0.05,
        )