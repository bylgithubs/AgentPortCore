"""Phase 21: Capability-Aware Replanner + Direct Handoff.

两个独立能力, Settings 独立控制:
  enable_capability_aware_replanner=True  → Replanner S2 增强
  direct_handoff_enabled=True             → 运行时绕过 Planner 的直接路由

A. CapabilityAwareReplanner (enable_capability_aware_replanner=True)
  扩展 Phase 12 BatchReplanner S2 fallback 策略:
    原逻辑: 语义相似度匹配 (Phase 4 capability_graph)
    新逻辑: 结构化 CapabilitySpec 精确匹配优先 → 语义相似度回退
             + 历史成功率加权 (AgentManifest.metrics.success_rate)
             + Phase 20 Manifest V2 capability_dependencies 约束

B. DirectHandoffRouter (direct_handoff_enabled=True)
  Agent 运行时直接将任务交给另一个 Agent, 不经过 Planner/Supervisor.
  与现有 BaseAgent.build_handoff_tools() 的区别:
    - build_handoff_tools() = Tool 级, LLM 自主决定是否调用
    - Direct Handoff = 路由级, 执行器自动绕过 Planner
  direct_handoff_max_depth 防止链式 handoff 无限递归.

依赖:
  Phase 20 AgentManifest V2 (CapabilitySpec + effective_pricing_tier)
  Phase 4 capability_graph.py (语义相似度 fallback)
  Phase 11 SupervisorLoop (绕过时需通知 Supervisor)
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger


@dataclass
class CapabilityMatchResult:
    """Phase 21 A: 结构化能力匹配结果."""
    target_capability: str
    candidate_slug: str
    match_type: Literal["exact_spec", "fuzzy_spec", "semantic_fallback", "reject"] = "reject"
    capability_score: float = 0.0
    success_rate_weight: float = 0.0
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    combined_score: float = 0.0
    reason: str = ""


# ── CapabilityAwareReplanner ──────────────────────────────────

class CapabilityAwareReplanner:
    """Phase 21 A: 结构化能力匹配 Replanner — 替代 Phase 12 S2 的纯语义匹配."""

    def __init__(self) -> None:
        self._registry: Any = None
        self._capability_graph: Any = None

    def _get_manifests(self) -> dict[str, Any]:
        if self._registry is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                self._registry = agent_registry
            except Exception:
                return {}
        return getattr(self._registry, "_manifests", {}) or {}

    def _get_capability_graph(self) -> Any | None:
        if self._capability_graph is not None:
            return self._capability_graph
        try:
            from agentportcore.engine.domain.dynamic.services.capability_graph import get_capability_graph
            self._capability_graph = get_capability_graph()
        except Exception:
            self._capability_graph = None
        return self._capability_graph

    def find_candidates(
        self,
        required_capability: str,
        *,
        exclude_slugs: set[str] | None = None,
        min_success_rate: float = 0.0,
        max_latency_ms: float | None = None,
        max_cost_usd: float | None = None,
    ) -> list[CapabilityMatchResult]:
        """Phase 21 A: 按 AgentManifest V2 CapabilitySpec 结构化匹配候选 Agent."""
        s = self._get_settings()
        enforce = getattr(s, "agent_manifest_v2_capability_enforcement", False) if s else False

        manifests = self._get_manifests()
        exclude_slugs = exclude_slugs or set()
        results: list[CapabilityMatchResult] = []

        for slug, manifest in manifests.items():
            if slug in exclude_slugs:
                continue
            if not getattr(manifest, "is_active", True):
                continue

            match = self._match_single(manifest, required_capability)

            if enforce and match.match_type not in ("exact_spec", "fuzzy_spec"):
                match.match_type = "reject"

            if match.match_type == "reject":
                continue

            metrics = getattr(manifest, "metrics", None)
            if metrics is not None:
                sr = getattr(metrics, "success_rate", 0.0)
                if sr < min_success_rate:
                    continue
                match.success_rate_weight = sr

            tier = self._get_pricing(manifest)
            if tier is not None:
                match.latency_ms = getattr(tier, "avg_latency_ms", 2000.0) or 2000.0
                match.cost_usd = tier.estimated_cost_per_run()
                if max_latency_ms is not None and match.latency_ms > max_latency_ms:
                    continue
                if max_cost_usd is not None and match.cost_usd > max_cost_usd:
                    continue

            match.combined_score = self._compute_combined(match)
            results.append(match)

        if results:
            results.sort(key=lambda r: r.combined_score, reverse=True)
            return results

        # Phase 4 语义相似度 fallback
        return self._semantic_fallback(required_capability, exclude_slugs)

    def _match_single(self, manifest: Any, required: str) -> CapabilityMatchResult:
        """单 Agent 能力匹配 — V2 CapabilitySpec 优先 → V1 fallback."""
        specs = getattr(manifest, "capability_specs", None) or []
        v2_fallback: bool = True
        try:
            from agentportcore.engine.config.settings import get_settings
            v2_fallback = getattr(get_settings(), "agent_manifest_v2_fallback_to_v1", True)
        except Exception:
            pass

        if specs:
            for spec in specs:
                key = getattr(spec, "capability_key", "")
                if key == required:
                    return CapabilityMatchResult(
                        target_capability=required,
                        candidate_slug=manifest.slug,
                        match_type="exact_spec",
                        capability_score=1.0,
                        reason=f"exact CapabilitySpec match: {key}",
                    )

            for spec in specs:
                key = getattr(spec, "capability_key", "")
                required_lower = required.lower()
                if key and (required_lower in key.lower() or key.lower() in required_lower):
                    return CapabilityMatchResult(
                        target_capability=required,
                        candidate_slug=manifest.slug,
                        match_type="fuzzy_spec",
                        capability_score=0.7,
                        reason=f"fuzzy CapabilitySpec match: {key} ≈ {required}",
                    )

        if v2_fallback:
            v1_keys = getattr(manifest, "get_capability_keys", None)
            if callable(v1_keys):
                keys = v1_keys()
            else:
                keys = set()
                for cap in getattr(manifest, "capabilities", []) or []:
                    name = getattr(cap, "name", None) or getattr(cap, "capability_name", None)
                    if name:
                        keys.add(name.lower())

            if required in keys:
                return CapabilityMatchResult(
                    target_capability=required,
                    candidate_slug=manifest.slug,
                    match_type="semantic_fallback",
                    capability_score=0.5,
                    reason=f"V1 capability fallback: {required} in {keys}",
                )

        return CapabilityMatchResult(
            target_capability=required,
            candidate_slug=manifest.slug,
            match_type="reject",
            reason="no matching capability found",
        )

    def _semantic_fallback(
        self, required_capability: str, exclude_slugs: set[str]
    ) -> list[CapabilityMatchResult]:
        """Phase 4 capability_graph 语义相似度 fallback — 无 CapabilitySpec 可用时."""
        cg = self._get_capability_graph()
        if cg is None:
            return []
        try:
            similar = cg.find_similar_agents(required_capability, top_k=5)
            results: list[CapabilityMatchResult] = []
            for item in similar:
                slug = getattr(item, "slug", item.get("slug", "")) if isinstance(item, dict) else ""
                if slug in exclude_slugs:
                    continue
                score = getattr(item, "similarity", item.get("similarity", 0.0)) if isinstance(item, dict) else 0.0
                results.append(CapabilityMatchResult(
                    target_capability=required_capability,
                    candidate_slug=slug,
                    match_type="semantic_fallback",
                    capability_score=float(score),
                    reason=f"Phase 4 capability_graph semantic similarity",
                ))
            return results
        except Exception as exc:
            logger.debug("CapabilityAwareReplanner semantic fallback failed: %s", exc)
            return []

    @staticmethod
    def _get_pricing(manifest: Any) -> Any | None:
        tier_method = getattr(manifest, "effective_pricing_tier", None)
        if callable(tier_method):
            try:
                return tier_method()
            except Exception:
                pass
        return getattr(manifest, "pricing_tier", None)

    @staticmethod
    def _compute_combined(match: CapabilityMatchResult) -> float:
        return (
            match.capability_score * 0.6
            + match.success_rate_weight * 0.3
            + max(0.0, 1.0 - match.cost_usd * 100) * 0.05
            + max(0.0, 1.0 - match.latency_ms / 20000) * 0.05
        )

    @staticmethod
    def _get_settings() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings
            return get_settings()
        except Exception:
            return None


# ── DirectHandoffRouter ───────────────────────────────────────

@dataclass
class DirectHandoffRequest:
    """Phase 21 B: Agent 运行时直接路由请求 — 绕过 Planner/Supervisor."""
    source_agent_slug: str
    target_agent_slug: str
    task_description: str
    input_payload: dict[str, Any] = field(default_factory=dict)
    parent_run_id: str | None = None
    depth: int = 0
    routing_reason: str = ""


@dataclass
class DirectHandoffResult:
    """Phase 21 B: Direct Handoff 执行结果."""
    success: bool = False
    target_agent_slug: str = ""
    depth_used: int = 0
    output: Any = None
    error: str | None = None
    elapsed_ms: float = 0.0
    fallback_to_planner: bool = False
    fallback_reason: str = ""


class DirectHandoffRouter:
    """Phase 21 B: 运行时直接路由 — Agent → Agent 绕过 Planner."""

    def __init__(self) -> None:
        self._agent_registry: Any = None

    def _get_max_depth(self) -> int:
        try:
            from agentportcore.engine.config.settings import get_settings
            return get_settings().direct_handoff_max_depth
        except Exception:
            return 2

    def _has_capability(self, manifest: Any, required: str) -> bool:
        matcher = getattr(manifest, "matches_capability", None)
        if callable(matcher):
            try:
                return matcher(required)
            except Exception:
                pass
        return required in getattr(manifest, "get_capability_keys", lambda: set())()

    async def route(self, request: DirectHandoffRequest) -> DirectHandoffResult:
        s = self._get_settings()
        if s is None or not getattr(s, "direct_handoff_enabled", False):
            return DirectHandoffResult(
                success=False,
                target_agent_slug=request.target_agent_slug,
                depth_used=request.depth,
                fallback_to_planner=True,
                fallback_reason="direct_handoff_enabled=False",
            )

        max_depth = self._get_max_depth()
        if request.depth >= max_depth:
            logger.warning(
                "DirectHandoff max_depth=%d reached (current=%d), source=%s target=%s — fallback to Planner",
                max_depth, request.depth, request.source_agent_slug, request.target_agent_slug,
            )
            return DirectHandoffResult(
                success=False,
                target_agent_slug=request.target_agent_slug,
                depth_used=request.depth,
                fallback_to_planner=True,
                fallback_reason=f"max_depth {max_depth} exceeded",
            )

        t0 = time.time()
        target_agent_cls = self._get_agent(request.target_agent_slug)
        if target_agent_cls is None:
            return DirectHandoffResult(
                success=False,
                target_agent_slug=request.target_agent_slug,
                depth_used=request.depth,
                elapsed_ms=(time.time() - t0) * 1000,
                error=f"target agent '{request.target_agent_slug}' not registered",
                fallback_to_planner=True,
                fallback_reason="target agent not found",
            )

        try:
            target = target_agent_cls()
            output = await self._invoke_agent(target, request)
            elapsed_ms = (time.time() - t0) * 1000
            logger.info(
                "DirectHandoff success: %s → %s, depth=%d, elapsed=%.1f ms",
                request.source_agent_slug, request.target_agent_slug, request.depth, elapsed_ms,
            )
            return DirectHandoffResult(
                success=True,
                target_agent_slug=request.target_agent_slug,
                depth_used=request.depth,
                output=output,
                elapsed_ms=round(elapsed_ms, 1),
            )
        except Exception as exc:
            elapsed_ms = (time.time() - t0) * 1000
            logger.warning(
                "DirectHandoff failed: %s → %s, depth=%d, error=%s — fallback to Planner",
                request.source_agent_slug, request.target_agent_slug, request.depth, exc,
            )
            return DirectHandoffResult(
                success=False,
                target_agent_slug=request.target_agent_slug,
                depth_used=request.depth,
                elapsed_ms=round(elapsed_ms, 1),
                error=str(exc),
                fallback_to_planner=True,
                fallback_reason=str(exc)[:200],
            )

    def _get_agent(self, slug: str) -> Any | None:
        if self._agent_registry is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                self._agent_registry = agent_registry
            except Exception:
                return None
        return self._agent_registry.get_agent(slug)

    async def _invoke_agent(self, agent: Any, request: DirectHandoffRequest) -> Any:
        if hasattr(agent, "arun"):
            try:
                return await agent.arun(request.task_description, **request.input_payload)
            except TypeError:
                return await agent.arun(request.task_description)
        if hasattr(agent, "run"):
            try:
                result = agent.run(request.task_description, **request.input_payload)
            except TypeError:
                result = agent.run(request.task_description)
            if hasattr(result, "__await__"):
                result = await result
            return result
        raise RuntimeError(f"target agent has no run/arun method")

    @staticmethod
    def _get_settings() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings
            return get_settings()
        except Exception:
            return None


def create_capability_aware_replanner() -> CapabilityAwareReplanner:
    return CapabilityAwareReplanner()


def create_direct_handoff_router() -> DirectHandoffRouter:
    return DirectHandoffRouter()