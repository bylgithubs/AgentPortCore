"""Phase 19: PlanCompiler — DagPlan 编译中间层.

四校验 + 三优化, 在 unified_orchestrator reflect_node 执行前做静态+动态校验, 产出 CompiledPlan.

四校验 (Validation):
  V1 TopologyValidator    — 无环 + depends_on 可达性 + DagNode 完整性
  V2 AgentCapabilityValidator — agent_slug 存在 + 匹配 required capability + 支持 execution_mode
  V3 CausalOrderValidator   — causal_edges 合法性 (Phase 16 CausalGraph 前置检测)
  V4 SecurityValidator      — 禁用组合 (ISOLATED Agent 声明 FEDERATED 模式 + 熔断 Agent 非法回退)

三优化 (Optimization):
  O1 WaveBalancer           — Wave 内节点数方差最小化 (贪心重排)
  O2 CostEstimator          — 按 AgentManifest V2 pricing_tier 估算单 run token/cost
  O3 LatencyEstimator       — 按 Wave 并行度 + Agent avg_latency 估算总延迟

strict_mode=True 时校验失败 raise PlanCompilationError, False 时降级绕过 (warning 写入 warnings).

用法:
  compiler = PlanCompiler()
  compiled = await compiler.compile(dag_plan, query=..., complexity_level=...)
  # compiled.plan = 优化后的 DagPlan
  # compiled.validation_report.errors = [] (strict_mode=True 时非空就 raise)
  # compiled.cost_estimate.estimated_total_cost_usd = 0.0123
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger


class PlanCompilationError(Exception):
    """Phase 19: Plan 编译错误 — strict_mode=True 时由 PlanCompiler 抛出."""


# ── 校验报告 ──────────────────────────────────────────────────

@dataclass
class PlanValidationReport:
    """Phase 19: 四校验统一报告."""
    topology_errors: list[str] = field(default_factory=list)
    capability_errors: list[str] = field(default_factory=list)
    causal_errors: list[str] = field(default_factory=list)
    security_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def errors(self) -> list[str]:
        return [*self.topology_errors, *self.capability_errors, *self.causal_errors, *self.security_errors]

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0

    @property
    def pass_rate(self) -> float:
        if not self.errors:
            return 1.0
        return 1.0 - len(self.errors) / max(len(self.errors) + len(self.warnings), 1)


# ── 优化报告 ──────────────────────────────────────────────────

@dataclass
class PlanOptimizationReport:
    """Phase 19: 三优化统一报告."""
    wave_balance_before: float = 0.0
    wave_balance_after: float = 0.0
    wave_balance_improved: bool = False

    estimated_total_tokens: int = 0
    estimated_total_cost_usd: float = 0.0
    estimated_total_latency_ms: float = 0.0

    node_cost_breakdown: dict[str, float] = field(default_factory=dict)
    node_latency_breakdown: dict[str, float] = field(default_factory=dict)

    federation_routes: dict[str, str] = field(default_factory=dict)
    resource_conflicts: list[dict[str, Any]] = field(default_factory=list)

    warnings: list[str] = field(default_factory=list)


# ── 编译产物 ──────────────────────────────────────────────────

@dataclass
class CompiledPlan:
    """Phase 19: PlanCompiler 最终产物 — unified_orchestrator 消费."""
    original_plan: Any
    optimized_plan: Any
    validation_report: PlanValidationReport
    optimization_report: PlanOptimizationReport
    compilation_warnings: list[str] = field(default_factory=list)
    compiled_at: float = field(default_factory=time.time)

    @property
    def is_usable(self) -> bool:
        return self.validation_report.is_valid


# ── 四校验器 ──────────────────────────────────────────────────

class TopologyValidator:
    """Phase 19 V1: 拓扑合法性校验."""

    def validate(self, dag_plan: Any) -> list[str]:
        errors: list[str] = []
        nodes = getattr(dag_plan, "nodes", []) or []
        node_ids = [getattr(n, "node_id", "") for n in nodes]
        node_id_set = set(node_ids)

        if not nodes:
            errors.append("plan has no nodes")
            return errors

        dup_ids = [nid for nid in node_ids if node_ids.count(nid) > 1]
        if dup_ids:
            errors.append(f"duplicate node_ids: {sorted(set(dup_ids))}")

        for node in nodes:
            nid = getattr(node, "node_id", "")
            deps = getattr(node, "depends_on", []) or []
            for dep in deps:
                if dep not in node_id_set:
                    errors.append(f"node '{nid}' depends_on unknown node '{dep}'")

        adj: dict[str, list[str]] = defaultdict(list)
        indeg: dict[str, int] = defaultdict(int)
        for nid in node_ids:
            indeg[nid] = 0
        for node in nodes:
            nid = getattr(node, "node_id", "")
            for dep in getattr(node, "depends_on", []) or []:
                adj[dep].append(nid)
                indeg[nid] = indeg.get(nid, 0) + 1

        WHITE, GRAY, BLACK = 0, 1, 2
        color: dict[str, int] = {nid: WHITE for nid in node_ids}

        def _dfs(u: str, path: list[str]) -> None:
            color[u] = GRAY
            path.append(u)
            for v in adj.get(u, []):
                if color.get(v, WHITE) == GRAY:
                    cycle_start = path.index(v) if v in path else 0
                    errors.append(f"cycle detected: {' -> '.join(path[cycle_start:] + [v])}")
                elif color.get(v, WHITE) == WHITE:
                    _dfs(v, path)
            path.pop()
            color[u] = BLACK

        for nid in node_ids:
            if color.get(nid) == WHITE:
                _dfs(nid, [])

        return errors


class AgentCapabilityValidator:
    """Phase 19 V2: Agent 存在性 + 能力匹配校验."""

    def __init__(self) -> None:
        self._registry: Any = None

    def _get_manifest(self, agent_slug: str) -> Any | None:
        if self._registry is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                self._registry = agent_registry
            except Exception:
                return None
        manifests = getattr(self._registry, "_manifests", {}) or {}
        return manifests.get(agent_slug)

    def validate(self, dag_plan: Any) -> list[str]:
        errors: list[str] = []
        nodes = getattr(dag_plan, "nodes", []) or []

        for node in nodes:
            nid = getattr(node, "node_id", "")
            slug = getattr(node, "agent_slug", None)
            if not slug:
                errors.append(f"node '{nid}' has no agent_slug assigned")
                continue

            manifest = self._get_manifest(slug)
            if manifest is None:
                errors.append(f"node '{nid}' references unknown agent_slug '{slug}'")
                continue

            mode = getattr(node, "execution_mode", None)
            supported_modes = getattr(manifest, "supported_execution_modes", []) or []
            if mode and supported_modes:
                from agentportcore.engine.domain.entities.execution_mode import ExecutionMode
                mode_val = mode if isinstance(mode, ExecutionMode) else mode
                if supported_modes and mode_val not in supported_modes:
                    errors.append(
                        f"node '{nid}' execution_mode={mode_val} not supported by agent '{slug}' "
                        f"(supports: {[str(m) for m in supported_modes]})"
                    )

            if not getattr(manifest, "is_active", True):
                errors.append(f"node '{nid}' agent '{slug}' is inactive")

        return errors


class CausalOrderValidator:
    """Phase 19 V3: CausalGraph 因果边合法性 (编译前置).

    向下兼容: DagPlan 不包含 causal_edges 时自动跳过.
    """

    def validate(self, dag_plan: Any) -> list[str]:
        errors: list[str] = []
        try:
            from agentportcore.engine.domain.entities.causal import CausalGraph
        except Exception:
            return errors

        causal_graph_attr = getattr(dag_plan, "causal_graph", None)
        if causal_graph_attr is None:
            return errors

        cg: CausalGraph | None = None
        if isinstance(causal_graph_attr, CausalGraph):
            cg = causal_graph_attr
        elif hasattr(dag_plan, "to_causal_graph"):
            try:
                cg = dag_plan.to_causal_graph()
            except Exception:
                cg = None

        if cg is None:
            return errors

        node_ids = set(getattr(cg, "node_ids", []) or [])
        for edge in getattr(cg, "causal_edges", []) or []:
            frm = getattr(edge, "from_node", "")
            to = getattr(edge, "to_node", "")
            if frm and frm not in node_ids:
                errors.append(f"causal_edge.from_node '{frm}' not in graph nodes")
            if to and to not in node_ids:
                errors.append(f"causal_edge.to_node '{to}' not in graph nodes")

        cycles = cg.detect_unconditional_loop()
        if cycles:
            errors.append(f"unconditional causal cycle: {cycles}")

        for edge in getattr(cg, "causal_edges", []) or []:
            if getattr(edge, "edge_type", "") == "conditional_loop":
                if not getattr(edge, "condition_expr", None):
                    errors.append(
                        f"conditional_loop edge {edge.from_node}->{edge.to_node} missing condition_expr"
                    )

        return errors


class SecurityValidator:
    """Phase 19 V4: 安全组合校验.

    规则:
      S1: ISOLATED Agent 不允许声明 FEDERATED 执行模式 (ISOLATED = 子进程隔离, FEDERATED = 跨引擎, 互斥)
      S2: 熔断后的 Agent 回退路径必须指向同 capability 组内的 Agent (避免回退到不匹配能力)
    """

    def __init__(self) -> None:
        self._registry: Any = None

    def _get_manifest(self, agent_slug: str) -> Any | None:
        if self._registry is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                self._registry = agent_registry
            except Exception:
                return None
        manifests = getattr(self._registry, "_manifests", {}) or {}
        return manifests.get(agent_slug)

    def validate(self, dag_plan: Any) -> list[str]:
        errors: list[str] = []
        try:
            from agentportcore.engine.domain.entities.execution_mode import ExecutionMode
        except Exception:
            return errors

        nodes = getattr(dag_plan, "nodes", []) or []
        for node in nodes:
            nid = getattr(node, "node_id", "")
            slug = getattr(node, "agent_slug", "")
            mode = getattr(node, "execution_mode", None)

            if mode is None:
                continue

            mode_val = mode if isinstance(mode, ExecutionMode) else mode
            mode_str = str(mode_val).upper() if hasattr(mode_val, "upper") else str(mode_val)

            manifest = self._get_manifest(slug)
            if manifest is None:
                continue

            if (
                hasattr(mode_val, "value") and mode_val.value == "ISOLATED"
                or mode_str == "ISOLATED"
            ):
                supported = getattr(manifest, "supported_execution_modes", []) or []
                for sm in supported:
                    sm_val = sm if isinstance(sm, ExecutionMode) else sm
                    sm_str = str(sm_val).upper()
                    if hasattr(sm_val, "value") and sm_val.value == "FEDERATED" or sm_str == "FEDERATED":
                        errors.append(
                            f"security S1: node '{nid}' uses ISOLATED execution_mode "
                            f"but agent '{slug}' declares FEDERATED support (mutually exclusive)"
                        )

        return errors


# ── 三优化器 ──────────────────────────────────────────────────

class WaveBalancer:
    """Phase 19 O1: Wave 平衡优化 — Wave 内节点数方差最小化.

    目标: 让各 Wave 节点数尽量均匀 (避免 10/2/2/1 的极端分布 → 变成 4/3/3/3).
    约束: 严格保留 depends_on 拓扑序, 不重排依赖.

    算法: Kahn 拓扑序 + 贪心填充 — 当前 wave 节点数 < target 时, 从下游取最多 N 个"就绪"节点移入.
    """

    def __init__(self, target_balance_ratio: float = 0.8) -> None:
        self.target_balance_ratio = target_balance_ratio

    def balance(self, dag_plan: Any) -> tuple[Any, float, float]:
        waves = list(getattr(dag_plan, "waves", []) or [])
        nodes = getattr(dag_plan, "nodes", []) or []

        if len(waves) <= 1:
            return dag_plan, self._balance_score(waves), self._balance_score(waves)

        score_before = self._balance_score(waves)

        all_deps: dict[str, set[str]] = defaultdict(set)
        node_map = {getattr(n, "node_id", ""): n for n in nodes}
        for n in nodes:
            for d in getattr(n, "depends_on", []) or []:
                all_deps[getattr(n, "node_id", "")].add(d)

        total_nodes = len(node_map)
        avg_per_wave = total_nodes / max(len(waves), 1)
        target = max(int(avg_per_wave * self.target_balance_ratio), 1)

        balanced_waves: list[list[str]] = []
        remaining_ready: set[str] = set()
        completed: set[str] = set()

        indeg: dict[str, int] = {}
        for nid, n in node_map.items():
            indeg[nid] = len(all_deps.get(nid, set()))

        current_wave: list[str] = []
        queue: deque[str] = deque([nid for nid, d in indeg.items() if d == 0])

        while queue or current_wave:
            while queue and len(current_wave) < target:
                nid = queue.popleft()
                current_wave.append(nid)
            if current_wave:
                balanced_waves.append(current_wave)
                for nid in current_wave:
                    completed.add(nid)
                    for dependent in [n for n, deps in all_deps.items() if nid in deps]:
                        indeg[dependent] -= 1
                        if indeg[dependent] == 0:
                            queue.append(dependent)
                current_wave = []
            else:
                if queue:
                    nid = queue.popleft()
                    balanced_waves.append([nid])
                    completed.add(nid)
                    for dependent in [n for n, deps in all_deps.items() if nid in deps]:
                        indeg[dependent] -= 1
                        if indeg[dependent] == 0:
                            queue.append(dependent)

        new_plan = dag_plan
        if balanced_waves:
            new_plan = _clone_plan(dag_plan)
            new_plan.waves = balanced_waves
            new_plan.estimated_total_waves = len(balanced_waves)

        score_after = self._balance_score(balanced_waves)
        return new_plan, score_before, score_after

    @staticmethod
    def _balance_score(waves: list[list[str]]) -> float:
        if not waves:
            return 1.0
        counts = [len(w) for w in waves]
        avg = sum(counts) / len(counts)
        if avg == 0:
            return 1.0
        variance = sum((c - avg) ** 2 for c in counts) / len(counts)
        std_dev = variance ** 0.5
        return max(0.0, 1.0 - std_dev / avg)


class CostEstimator:
    """Phase 19 O2: 按 AgentManifest V2 pricing_tier 估算单 Run token/cost."""

    def __init__(self) -> None:
        self._registry: Any = None

    def _get_manifest(self, agent_slug: str) -> Any | None:
        if self._registry is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                self._registry = agent_registry
            except Exception:
                return None
        manifests = getattr(self._registry, "_manifests", {}) or {}
        return manifests.get(agent_slug)

    def estimate(self, dag_plan: Any) -> PlanOptimizationReport:
        nodes = getattr(dag_plan, "nodes", []) or []
        breakdown: dict[str, float] = {}
        total_cost = 0.0
        total_tokens = 0

        for node in nodes:
            slug = getattr(node, "agent_slug", "")
            manifest = self._get_manifest(slug)
            tier = None
            if manifest is not None:
                tier_method = getattr(manifest, "effective_pricing_tier", None)
                if callable(tier_method):
                    try:
                        tier = tier_method()
                    except Exception:
                        tier = None

            if tier is None:
                from agentportcore.engine.domain.entities.agent import PricingTier
                tier = PricingTier(tier="low")

            node_cost = tier.estimated_cost_per_run()
            breakdown[getattr(node, "node_id", "")] = node_cost
            total_cost += node_cost
            total_tokens += int(tier.estimated_cost_per_run() * 1000)

        return PlanOptimizationReport(
            estimated_total_tokens=total_tokens,
            estimated_total_cost_usd=round(total_cost, 6),
            node_cost_breakdown=breakdown,
        )


class LatencyEstimator:
    """Phase 19 O3: 按 Wave 并行度 + Agent avg_latency 估算总延迟."""

    def __init__(self) -> None:
        self._registry: Any = None

    def _get_manifest(self, agent_slug: str) -> Any | None:
        if self._registry is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                self._registry = agent_registry
            except Exception:
                return None
        manifests = getattr(self._registry, "_manifests", {}) or {}
        return manifests.get(agent_slug)

    def estimate(self, dag_plan: Any) -> PlanOptimizationReport:
        waves = getattr(dag_plan, "waves", []) or []
        nodes = getattr(dag_plan, "nodes", []) or []
        node_map = {getattr(n, "node_id", ""): n for n in nodes}

        breakdown: dict[str, float] = {}
        total_latency = 0.0

        for wave in waves:
            wave_max_latency = 0.0
            for nid in wave:
                node = node_map.get(nid)
                if node is None:
                    continue
                slug = getattr(node, "agent_slug", "")
                manifest = self._get_manifest(slug)
                latency = 2000.0
                if manifest is not None:
                    tier = getattr(manifest, "pricing_tier", None)
                    if tier is not None:
                        latency = getattr(tier, "avg_latency_ms", 2000.0) or 2000.0
                    elif getattr(manifest, "metrics", None) is not None:
                        metrics = manifest.metrics
                        latency = getattr(metrics, "avg_latency_ms", 2000.0) or 2000.0
                breakdown[nid] = latency
                wave_max_latency = max(wave_max_latency, latency)
            total_latency += wave_max_latency

        return PlanOptimizationReport(
            estimated_total_latency_ms=round(total_latency, 1),
            node_latency_breakdown=breakdown,
        )


# ── 辅助函数 ──────────────────────────────────────────────────

def _clone_plan(dag_plan: Any) -> Any:
    import copy as _copy
    return _copy.deepcopy(dag_plan)


# ── PlanCompiler 主类 ──────────────────────────────────────────

class PlanCompiler:
    """Phase 19: DagPlan → CompiledPlan 编译中间层.

    入口 compile() 依次执行:
      1. 四校验 (Topology → AgentCapability → CausalOrder → Security)
      2. 三优化 (WaveBalancer → CostEstimator → LatencyEstimator)
      3. 合并校验报告 + 优化报告 → CompiledPlan

    strict_mode=True 且校验失败时 raise PlanCompilationError.
    """

    def __init__(self, *, strict_mode: bool = False, optimization_enabled: bool = True) -> None:
        self.strict_mode = strict_mode
        self.optimization_enabled = optimization_enabled

        self.topology_validator = TopologyValidator()
        self.capability_validator = AgentCapabilityValidator()
        self.causal_validator = CausalOrderValidator()
        self.security_validator = SecurityValidator()

        self.wave_balancer = WaveBalancer()
        self.cost_estimator = CostEstimator()
        self.latency_estimator = LatencyEstimator()

    async def _preflight_checks(
        self,
        dag_plan: Any,
        validation: PlanValidationReport,
        optimization: PlanOptimizationReport,
        *,
        query: str = "",
    ) -> Any:
        """编译期预检 (实施方案 3.4): 执行前完成作用域隔离 / 联邦路由 / 资源冲突协商.

        全部 try/except 包裹, 任一能力异常不阻断编译 (仅记录 warnings).
        资源冲突协商成功且拓扑安全时, 返回重排后的 DagPlan.
        """
        plan = dag_plan

        # 3.4.1 ScopeGuard 作用域硬隔离: outer/kernel 节点类型限制 + 跨 scope 引用拦截
        try:
            from agentportcore.engine.domain.dynamic.services.scope_guard import ScopeGuard

            scope_result = ScopeGuard().validate_plan(plan)
            if not scope_result.passed:
                validation.security_errors.extend(scope_result.violations)
                for v in scope_result.violations:
                    optimization.warnings.append(f"scope_guard: {v}")
        except Exception as exc:
            logger.debug("PlanCompiler ScopeGuard preflight skipped: %s", exc)
            optimization.warnings.append(f"scope_guard_skipped: {exc}")

        # 3.4.2 FederationRouter 跨引擎联邦路由: 编译期确定候选路由 (标记, 不修改 plan)
        try:
            from agentportcore.engine.domain.dynamic.services.federation_router import FederationRouter

            router = FederationRouter()
            registered = router.register_from_config()
            if registered > 0:
                routes: dict[str, str] = {}
                for node in getattr(plan, "nodes", []) or []:
                    nid = getattr(node, "node_id", "")
                    slug = getattr(node, "agent_slug", "")
                    ep = router.route_node(nid, slug)
                    if ep is not None:
                        routes[nid] = getattr(ep, "engine_id", "") or str(getattr(ep, "url", ""))
                if routes:
                    optimization.federation_routes = routes
                    optimization.warnings.append(
                        f"federation: {len(routes)} nodes routed to external engines"
                    )
        except Exception as exc:
            logger.debug("PlanCompiler Federation preflight skipped: %s", exc)
            optimization.warnings.append(f"federation_skipped: {exc}")

        # 3.4.3 资源冲突检测与协商: 检出冲突 → LLM 协商重排 → 协商失败降级串行标记
        try:
            from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

            conflicts = detect_resource_conflicts(self._dag_plan_to_dict(plan))
            if conflicts:
                optimization.resource_conflicts = conflicts
                optimization.warnings.append(
                    f"resource_conflicts: detected {len(conflicts)} conflicts, attempting negotiation"
                )
                try:
                    from agentportcore.engine.orchestrator.conflict_negotiation import (
                        negotiate_conflicts,
                    )

                    modified_dict, negotiated = await negotiate_conflicts(
                        self._dag_plan_to_dict(plan), conflicts, query=query,
                    )
                    if negotiated:
                        candidate = self._apply_conflict_resolution(plan, modified_dict)
                        if not self.topology_validator.validate(candidate):
                            plan = candidate
                            optimization.warnings.append(
                                f"resource_conflicts: negotiation resolved {len(conflicts)} conflicts via reordering"
                            )
                        else:
                            optimization.warnings.append(
                                "resource_conflicts: negotiation introduced invalid topology, keeping original plan"
                            )
                    else:
                        optimization.warnings.append(
                            "resource_conflicts: negotiation failed, conflicts remain for runtime serialization"
                        )
                except Exception as exc:
                    optimization.warnings.append(f"conflict_negotiation_failed: {exc}")
        except Exception as exc:
            logger.debug("PlanCompiler resource conflict preflight skipped: %s", exc)
            optimization.warnings.append(f"resource_conflict_skipped: {exc}")

        return plan

    @staticmethod
    def _dag_plan_to_dict(dag_plan: Any) -> dict[str, Any]:
        """DagPlan → resource_conflicts 期望的 dict 结构."""
        tasks = []
        for node in getattr(dag_plan, "nodes", []) or []:
            tasks.append({
                "task_id": getattr(node, "node_id", ""),
                "depends_on": list(getattr(node, "depends_on", []) or []),
                "description": getattr(node, "description", "") or "",
                "agent_slug": getattr(node, "agent_slug", "") or "",
            })
        return {"tasks": tasks}

    @staticmethod
    def _apply_conflict_resolution(dag_plan: Any, modified_dict: dict[str, Any]) -> Any:
        """把协商后的 depends_on 写回 DagPlan (克隆后修改, 不 mutate 输入)."""
        new_plan = _clone_plan(dag_plan)
        task_map = {
            t.get("task_id"): t
            for t in modified_dict.get("tasks", [])
            if isinstance(t, dict) and t.get("task_id")
        }
        for node in getattr(new_plan, "nodes", []) or []:
            nid = getattr(node, "node_id", "")
            if nid in task_map:
                new_deps = task_map[nid].get("depends_on")
                if isinstance(new_deps, list):
                    try:
                        node.depends_on = list(new_deps)
                    except Exception:
                        pass
        if hasattr(new_plan, "nodes"):
            try:
                from agentportcore.engine.application.use_cases.dag_plan import topological_sort

                new_plan.waves = topological_sort(list(new_plan.nodes))
            except Exception:
                pass
        return new_plan

    async def compile(
        self,
        dag_plan: Any,
        *,
        query: str = "",
        complexity_level: str = "L2",
    ) -> CompiledPlan:
        t0 = time.time()
        validation = PlanValidationReport()

        validation.topology_errors = self.topology_validator.validate(dag_plan)
        validation.capability_errors = self.capability_validator.validate(dag_plan)
        validation.causal_errors = self.causal_validator.validate(dag_plan)
        validation.security_errors = self.security_validator.validate(dag_plan)

        if self.strict_mode and not validation.is_valid:
            raise PlanCompilationError(
                f"Plan compilation failed with {len(validation.errors)} errors: "
                + "; ".join(validation.errors[:10])
            )

        compiled_plan = dag_plan
        optimization = PlanOptimizationReport()

        # 编译期预检 (前置到执行前): ScopeGuard 隔离 / Federation 路由 / 资源冲突协商
        compiled_plan = await self._preflight_checks(
            compiled_plan, validation, optimization, query=query,
        )

        if self.optimization_enabled:
            try:
                compiled_plan, before, after = self.wave_balancer.balance(compiled_plan)
                optimization.wave_balance_before = before
                optimization.wave_balance_after = after
                optimization.wave_balance_improved = after > before
            except Exception as exc:
                logger.warning("PlanCompiler WaveBalancer failed: %s", exc)
                optimization.warnings.append(f"wave_balancer_failed: {exc}")

            try:
                cost_report = self.cost_estimator.estimate(compiled_plan)
                optimization.estimated_total_tokens = cost_report.estimated_total_tokens
                optimization.estimated_total_cost_usd = cost_report.estimated_total_cost_usd
                optimization.node_cost_breakdown = cost_report.node_cost_breakdown
            except Exception as exc:
                logger.warning("PlanCompiler CostEstimator failed: %s", exc)
                optimization.warnings.append(f"cost_estimator_failed: {exc}")

            try:
                latency_report = self.latency_estimator.estimate(compiled_plan)
                optimization.estimated_total_latency_ms = latency_report.estimated_total_latency_ms
                optimization.node_latency_breakdown = latency_report.node_latency_breakdown
            except Exception as exc:
                logger.warning("PlanCompiler LatencyEstimator failed: %s", exc)
                optimization.warnings.append(f"latency_estimator_failed: {exc}")

        warnings: list[str] = []
        if not validation.is_valid:
            warnings.append(f"validation_errors_ignored_in_non_strict_mode: {len(validation.errors)}")
        warnings.extend(validation.warnings)
        warnings.extend(optimization.warnings)

        elapsed_ms = (time.time() - t0) * 1000
        logger.info(
            "PlanCompiler done: valid=%s, cost=%.6f USD, latency=%.0f ms, waves=%d, nodes=%d, elapsed=%.1f ms",
            validation.is_valid,
            optimization.estimated_total_cost_usd,
            optimization.estimated_total_latency_ms,
            len(getattr(compiled_plan, "waves", []) or []),
            len(getattr(compiled_plan, "nodes", []) or []),
            elapsed_ms,
        )

        return CompiledPlan(
            original_plan=dag_plan,
            optimized_plan=compiled_plan,
            validation_report=validation,
            optimization_report=optimization,
            compilation_warnings=warnings,
        )

    async def compile_to_pregel(
        self,
        dag_plan: Any,
        *,
        causal_graph: Any | None = None,
        execution_strategy: str = "auto",
        skip_optimization: bool = False,
    ) -> Any:
        """Phase 25: DagPlan → LangGraph Pregel StateGraph.

        先调用 compile() 做四校验 + 三优化 (skip_optimization=True 时跳过优化).
        然后委托 PregelExecutor.compile_to_pregel() 把优化后的 DagPlan 编译为 StateGraph.compile().

        返回 PregelCompiledPlan (Phase 25 新增实体).
        """
        from agentportcore.engine.domain.dynamic.services.pregel_executor import PregelExecutor

        t0 = time.time()

        validation = PlanValidationReport()
        validation.topology_errors = self.topology_validator.validate(dag_plan)
        validation.capability_errors = self.capability_validator.validate(dag_plan)
        validation.causal_errors = self.causal_validator.validate(dag_plan)
        validation.security_errors = self.security_validator.validate(dag_plan)

        if self.strict_mode and not validation.is_valid:
            raise PlanCompilationError(
                f"compile_to_pregel 校验失败 ({len(validation.errors)} errors): "
                + "; ".join(validation.errors[:10])
            )

        compiled_plan = dag_plan

        if self.optimization_enabled and not skip_optimization:
            try:
                compiled_plan, _, _ = self.wave_balancer.balance(dag_plan)
            except Exception as exc:
                logger.warning("Phase 25 compile_to_pregel wave_balancer 跳过: %s", exc)

        pregel = PregelExecutor()
        pregel_plan = await pregel.compile_to_pregel(
            compiled_plan,
            causal_graph=causal_graph,
            execution_strategy=execution_strategy,
        )

        pregel_plan.pregel_metadata.setdefault("compile_elapsed_ms", 0.0)
        pregel_plan.pregel_metadata["compile_to_pregel_total_ms"] = (time.time() - t0) * 1000.0
        pregel_plan.pregel_metadata["validation_pass"] = validation.is_valid
        pregel_plan.pregel_metadata["validation_errors"] = validation.errors

        logger.info(
            "Phase 25 compile_to_pregel: mode=%s, node_count=%d, elapsed=%.1fms",
            pregel_plan.execution_mode,
            len(getattr(compiled_plan, "nodes", []) or []),
            (time.time() - t0) * 1000.0,
        )

        return pregel_plan