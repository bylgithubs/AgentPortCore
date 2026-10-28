from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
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

    default_middlewares: list[str] = field(default_factory=list)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.slug:
            errors.append("slug is required")
        if self.max_subagent_depth < 0:
            errors.append("max_subagent_depth must be >= 0")
        if self.max_subagent_depth == 0 and self.is_subagent_capable:
            errors.append(
                "max_subagent_depth=0 but is_subagent_capable=True — "
                "set is_subagent_capable=False to prevent any recursion"
            )
        return errors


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
        self, manifest: AgentManifest, context_registry: dict[str, type[BaseContext]] | None = None
    ) -> BaseContext:
        ctx_cls: type[BaseContext] | None = None
        if manifest.context_schema_slug and context_registry:
            ctx_cls = context_registry.get(manifest.context_schema_slug)
        if ctx_cls is None:
            from agentportcore.engine.domain.entities.context import BaseContext
            ctx_cls = BaseContext

        base_ctx = ctx_cls()
        merged = base_ctx.merge_overrides(manifest.default_config)
        merged = merged.merge_overrides(self.config_overrides)
        self.resolved_context = merged
        return merged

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