from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentportcore.engine.domain.entities.context import BaseContext, configurable


@dataclass
class DeepResearchContext(BaseContext):
    """深度研究骨架的 Context Schema — 复杂 BaseContext 子类示例.

    融合方案中 AgentManifest.context_schema_slug = "deep_research" 对应此类.
    """

    research_depth: int = configurable(default=3, kind="model", role="user", min_value=1, max_value=5)
    search_engine: str = configurable(default="google", kind="tool", role="user", choices=["google", "bing", "duckduckgo"])
    max_sources: int = configurable(default=10, kind="model", role="user")
    fact_check_enabled: bool = configurable(default=True, kind="policy", role="user")
    citation_style: str = configurable(default="APA", kind="runtime", role="user", choices=["APA", "MLA", "Chicago", "inline"])
    synthesis_mode: str = configurable(default="balanced", kind="model", role="admin", choices=["balanced", "pro_con", "chronological"])


@dataclass
class CodeReviewContext(BaseContext):
    """代码审查骨架的 Context Schema."""

    review_strictness: str = configurable(default="normal", kind="model", role="user", choices=["lenient", "normal", "strict"])
    focus_areas: list[str] = configurable(default_factory=lambda: ["security", "performance", "readability"], kind="policy", role="user")
    auto_fix: bool = configurable(default=False, kind="runtime", role="admin")
    language_version: str | None = configurable(default=None, kind="runtime", role="user")


@dataclass
class DataAnalysisContext(BaseContext):
    """数据分析骨架的 Context Schema."""

    statistical_method: str = configurable(default="descriptive", kind="model", role="user", choices=["descriptive", "inferential", "predictive"])
    visualization_library: str = configurable(default="plotly", kind="tool", role="user")
    max_rows: int = configurable(default=100000, kind="runtime", role="admin")
    missing_value_strategy: str = configurable(default="drop", kind="model", role="user", choices=["drop", "fill_mean", "fill_median", "keep"])


def register_builtin_contexts(registry: Any) -> None:
    """注册内置 BaseContext 子类到 ContextRegistryPort."""
    registry.register("base", BaseContext)
    registry.register("deep_research", DeepResearchContext)
    registry.register("code_review", CodeReviewContext)
    registry.register("data_analysis", DataAnalysisContext)
