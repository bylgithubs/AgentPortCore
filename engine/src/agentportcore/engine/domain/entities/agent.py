from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from agentportcore.engine.domain.entities.context import BaseContext
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode
from agentportcore.engine.domain.entities.share import SharePolicy

if TYPE_CHECKING:
    from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class ToolManifest:
    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    side_effect: str = "read_only"


@dataclass
class AgentMetrics:
    total_runs: int = 0
    success_count: int = 0
    failure_count: int = 0
    avg_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    avg_token_cost: float = 0.0

    @property
    def success_rate(self) -> float:
        if self.total_runs == 0:
            return 0.0
        return self.success_count / self.total_runs

    def update_from_run(self, succeeded: bool, latency_ms: float, token_cost: float) -> None:
        self.total_runs += 1
        if succeeded:
            self.success_count += 1
        else:
            self.failure_count += 1
        self.avg_latency_ms = (self.avg_latency_ms * (self.total_runs - 1) + latency_ms) / self.total_runs
        self.avg_token_cost = (self.avg_token_cost * (self.total_runs - 1) + token_cost) / self.total_runs


@dataclass
class PricingTier:
    """Phase 20: Agent 成本预估结构化契约."""
    tier: Literal["free", "low", "medium", "high", "premium"] = "low"
    cost_per_1k_input_tokens: float = 0.001
    cost_per_1k_output_tokens: float = 0.002
    avg_latency_ms: float = 2000.0
    max_latency_ms: float = 15000.0

    @property
    def estimated_cost_per_run(self, avg_input_tokens: int = 4000, avg_output_tokens: int = 1000) -> float:
        return (
            avg_input_tokens / 1000 * self.cost_per_1k_input_tokens
            + avg_output_tokens / 1000 * self.cost_per_1k_output_tokens
        )


@dataclass
class CapabilitySpec:
    """Phase 20: 结构化能力契约 —— AgentManifest V2 核心字段.

    与 Phase 4 capability_graph.py 中的 AgentCapability (value_objects) 互补:
    - AgentCapability = 自由文本 + 标签 + 元数据 (Phase 4 语义匹配用)
    - CapabilitySpec = 结构化 + 可机器校验 (Phase 19 PlanCompiler + Phase 21 Replanner 用)

    V1 未声明 CapabilitySpec 时自动 fallback: 从 capabilities 列表抽取 name 字段.
    """
    capability_key: str
    capability_group: str = "general"
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    required_tools: list[str] = field(default_factory=list)
    confidence_threshold: float = 0.0
    tags: list[str] = field(default_factory=list)


@dataclass
class AgentManifest:
    slug: str
    name: str
    version: str = "0.1.0"
    author: str = ""
    description: str = ""
    capabilities: list[AgentCapability] = field(default_factory=list)
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    tools: list[ToolManifest] = field(default_factory=list)
    knowledge_bases: list[str] = field(default_factory=list)
    mcp_servers: list[str] = field(default_factory=list)
    metrics: AgentMetrics = field(default_factory=AgentMetrics)
    tags: list[str] = field(default_factory=list)
    is_active: bool = True
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    context_schema_slug: str | None = None
    default_config: dict[str, Any] = field(default_factory=dict)
    supported_execution_modes: list[ExecutionMode] = field(default_factory=list)

    is_subagent_capable: bool = True
    max_subagent_depth: int = 1
    referenced_subagents: list[str] = field(default_factory=list)

    supported_plan_levels: tuple[str, ...] = ("direct",)
    can_orchestrate: bool = False
    exposes_as_tool: bool = False

    default_middlewares: list[str] = field(default_factory=list)

    scope: Literal["global", "tenant"] = "global"
    required_roles: list[str] = field(default_factory=list)

    # ── Phase 20: AgentManifest V2 结构化契约 ───────────────────
    capability_specs: list[CapabilitySpec] = field(default_factory=list)
    pricing_tier: PricingTier | None = None
    supported_complexity_levels: tuple[str, ...] = ("L1", "L2", "L3")
    max_latency_ms: float | None = None
    capability_dependencies: list[str] = field(default_factory=list)

    def get_capability_keys(self) -> set[str]:
        """Phase 20: 统一获取 Agent 的所有能力 key (V2 优先 → V1 fallback)."""
        if self.capability_specs:
            return {c.capability_key for c in self.capability_specs}
        v1_keys: set[str] = set()
        for cap in self.capabilities:
            name = getattr(cap, "name", None) or getattr(cap, "capability_name", None)
            if name:
                v1_keys.add(name.lower())
        return v1_keys

    def matches_capability(self, required_capability: str) -> bool:
        """Phase 20: 结构化精确匹配 + 大小写不敏感模糊匹配 fallback."""
        keys = self.get_capability_keys()
        if required_capability in keys:
            return True
        required_lower = required_capability.lower()
        return any(required_lower in k or k in required_lower for k in keys)

    def effective_pricing_tier(self) -> PricingTier:
        """Phase 20: 返回定价信息 (manifest 声明 → metrics 推导 → 最低 fallback)."""
        if self.pricing_tier is not None:
            return self.pricing_tier
        if self.metrics.avg_token_cost > 0:
            tier = PricingTier(tier="low")
            tier.cost_per_1k_input_tokens = self.metrics.avg_token_cost * 0.8
            tier.cost_per_1k_output_tokens = self.metrics.avg_token_cost * 0.2
            return tier
        return PricingTier(tier="low")

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.slug:
            errors.append("slug is required")
        if self.max_subagent_depth < 0:
            errors.append("max_subagent_depth must be >= 0")
        for sub in self.referenced_subagents:
            if self.max_subagent_depth < 1:
                errors.append(
                    f"manifest references subagent '{sub}' but max_subagent_depth={self.max_subagent_depth}"
                )
        if self.scope not in ("global", "tenant"):
            errors.append(f"scope must be 'global' or 'tenant', got '{self.scope}'")

        if self.can_orchestrate:
            if "plan_execute" not in self.supported_plan_levels:
                errors.append(
                    f"can_orchestrate=True but supported_plan_levels={self.supported_plan_levels} "
                    f"must include 'plan_execute'"
                )
        else:
            if "plan_execute" in self.supported_plan_levels:
                errors.append(
                    "can_orchestrate=False but supported_plan_levels contains 'plan_execute' "
                    "— set can_orchestrate=True (plan_execute requires a planner-capable skeleton)"
                )
            if "full_orchestration" in self.supported_plan_levels:
                errors.append(
                    "can_orchestrate=False but supported_plan_levels contains 'full_orchestration' "
                    "— full_orchestration requires can_orchestrate=True, "
                    "either set can_orchestrate=True or remove 'full_orchestration'"
                )

        if not self.is_subagent_capable and "sequential" in self.supported_plan_levels:
            errors.append(
                "is_subagent_capable=False but supported_plan_levels contains 'sequential' "
                "— sequential plan requires subagent capability"
            )

        # ── Phase 20: AgentManifest V2 校验 ──────────────────────
        if self.capability_specs:
            seen_keys: set[str] = set()
            for i, spec in enumerate(self.capability_specs):
                if not spec.capability_key:
                    errors.append(f"capability_specs[{i}].capability_key is required")
                elif spec.capability_key in seen_keys:
                    errors.append(f"capability_specs: duplicate capability_key '{spec.capability_key}'")
                seen_keys.add(spec.capability_key)

        if self.pricing_tier is not None:
            if self.pricing_tier.estimated_cost_per_run() < 0:
                errors.append("pricing_tier: negative cost values not allowed")

        return errors

    def validate_with_registry(self, agent_registry: Any | None = None) -> list[str]:
        errors = self.validate()
        if not self.referenced_subagents:
            return errors

        registry = agent_registry
        if registry is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry as _global
                registry = _global
            except Exception:
                return errors

        for sub_slug in self.referenced_subagents:
            sub_manifest = getattr(registry, "_manifests", {}).get(sub_slug) if registry else None
            if sub_manifest is None:
                errors.append(
                    f"referenced_subagent '{sub_slug}' not found in agent_registry — "
                    f"make sure the skeleton is registered before referencing"
                )
                continue
            if not getattr(sub_manifest, "is_subagent_capable", True):
                errors.append(
                    f"referenced_subagent '{sub_slug}' has is_subagent_capable=False — "
                    f"it cannot be referenced by other agents"
                )
        return errors

    def derive_instance(
        self,
        *,
        tenant_id: str,
        owner_user_id: str,
        config_overrides: dict[str, Any] | None = None,
        share_policy: SharePolicy | None = None,
        is_subagent: bool = False,
    ) -> AgentConfigInstance:
        return AgentConfigInstance(
            manifest_slug=self.slug,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            config_overrides=config_overrides or {},
            share_policy=share_policy or SharePolicy(),
            is_subagent=is_subagent,
            referenced_subagents=list(self.referenced_subagents),
        )


@dataclass
class AgentConfigInstance:
    """骨架(BaseAgent/AgentManifest) 和 运行时(AgentRun) 的中间层.

    一个骨架可以派生多个实例 — 类似 AAP 的 Agent 表设计:
      AgentManifest("深度研究编排器")
        → AgentConfigInstance("用户A的研究员")  → AgentRun #1
        → AgentConfigInstance("用户B的团队研究员") → AgentRun #2
    """

    manifest_slug: str
    tenant_id: str
    owner_user_id: str

    instance_id: UUID = field(default_factory=uuid4)
    config_overrides: dict[str, Any] = field(default_factory=dict)
    resolved_context: BaseContext | None = None

    share_policy: SharePolicy = field(default_factory=lambda: SharePolicy())

    is_subagent: bool = False
    referenced_subagents: list[str] = field(default_factory=list)

    version: str = "1.0.0"
    icon_url: str = ""
    description: str = ""
    is_default: bool = False

    preferred_execution_mode: ExecutionMode | None = None

    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def resolve_context(
        self, manifest: AgentManifest, context_registry: Any | None = None
    ) -> BaseContext:
        ctx_cls: type[BaseContext] | None = None
        registry = context_registry
        if registry is None:
            from agentportcore.engine.domain.entities.context import context_registry as _global_registry
            registry = _global_registry
        if manifest.context_schema_slug and registry is not None:
            ctx_cls = registry.get(manifest.context_schema_slug)
            if ctx_cls is None:
                try:
                    from loguru import logger as _l
                    _l.warning(
                        f"[{manifest.slug}] resolve_context: context_schema_slug='{manifest.context_schema_slug}' "
                        f"not found in context_registry — falling back to BaseContext. "
                        f"Available: {list(registry.list_all().keys())}"
                    )
                except Exception:
                    pass
        if ctx_cls is None:
            from agentportcore.engine.domain.entities.context import BaseContext
            ctx_cls = BaseContext

        base_ctx = ctx_cls()
        merged = base_ctx.merge_overrides(manifest.default_config)
        merged = merged.merge_overrides(self.config_overrides)
        self.resolved_context = merged
        return merged

    def resolve_available_resources(
        self,
        manifest: AgentManifest,
        user_id: str | None = None,
    ) -> dict[str, list[str]]:
        tool_ids: list[str] = []
        try:
            from agentportcore.engine.interfaces.tool_registry import tool_registry
            tool_ids = [getattr(t, "tool_id", str(t)) for t in tool_registry.list_all()]
        except Exception:
            pass
        if not tool_ids:
            tool_ids = [getattr(t, "tool_id", str(t)) for t in manifest.tools]

        sub_slugs: list[str] = []
        try:
            from agentportcore.engine.agents.registry import agent_registry
            all_subs = agent_registry.list_subagent_capable()
            sub_slugs = [m.slug for m in all_subs]
        except Exception:
            pass
        if not sub_slugs:
            sub_slugs = list(manifest.referenced_subagents)

        return {
            "tools": tool_ids,
            "knowledge_bases": list(manifest.knowledge_bases),
            "mcp_servers": list(manifest.mcp_servers),
            "referenced_subagents": sub_slugs,
        }

    def effective_max_subagent_depth(self, manifest: AgentManifest) -> int:
        if self.is_subagent:
            return 0
        manifest_depth = manifest.max_subagent_depth
        override_depth = self.config_overrides.get("max_subagent_depth")
        if isinstance(override_depth, int) and override_depth >= 0:
            return min(manifest_depth, override_depth)
        return manifest_depth

    def validate_tenant_scope(self, manifest: AgentManifest) -> list[str]:
        errors: list[str] = []
        if manifest.scope == "tenant" and not self.tenant_id:
            errors.append(
                f"manifest[{manifest.slug}] is tenant-scoped "
                "but instance has empty tenant_id"
            )
        if manifest.scope == "global" and self.tenant_id:
            errors.append(
                f"manifest[{manifest.slug}] is global-scoped "
                f"but instance has tenant_id={self.tenant_id} "
                "(should be empty)"
            )
        return errors

    def check_visible(self, user_id: str, dept_id: str, tenant_id: str) -> bool:
        if self.owner_user_id == user_id:
            return True
        return self.share_policy.is_visible_to(user_id, dept_id, tenant_id)

    def bump_version(self) -> None:
        parts = self.version.split(".")
        if len(parts) >= 3:
            patch = int(parts[-1]) + 1
            self.version = ".".join(parts[:-1]) + f".{patch}"
        else:
            self.version = f"{self.version}.1"
        self.updated_at = utc_now()