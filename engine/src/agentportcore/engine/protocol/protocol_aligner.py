"""Phase 24: Protocol Aligner — AgentManifest V2 自动注入 A2A Agent Card / MCP Tool / AG-UI Event.

AgentManifest V2 新增字段（CapabilitySpec、PricingTier 等）需要自动桥接到三大协议层,
避免协议层重复手动同步 Manifest 字段. 本模块实现:

  1. A2A Agent Card Enricher:
     - 自动将 CapabilitySpec 转成 A2AAgentSkill
     - 自动将 PricingTier 转成 cost_estimate / latency_estimate
     - 复杂度等级转成 supported_complexity_levels

  2. MCP Tool Schema Enricher:
     - AgentManifest V2 CapabilitySpec 转成 MCP Tool input/output JSON Schema
     - PricingTier 转成 MCP Tool cost_annotation (MCP 2026 新字段)

  3. AG-UI Event Enricher:
     - Reflection/Self-Reflection 结果自动桥接到 AG-UI custom event
     - PlanCompiler 校验/优化结果桥接到 AG-UI PlanUpdate event

Settings: protocol_alignment_enabled=True (默认).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class AlignmentReport:
    """Phase 24: 协议对齐报告."""
    a2a_enriched_count: int = 0
    mcp_enriched_count: int = 0
    agui_event_mappings: int = 0
    errors: list[str] = field(default_factory=list)


# ── A2A Agent Card Enricher ──────────────────────────────────

def enrich_a2a_agent_card(card: Any, manifest: Any) -> None:
    """Phase 24 A: AgentManifest V2 → A2AAgentCard enrichment.

    - CapabilitySpec → A2AAgentSkill list
    - PricingTier → cost_estimate / latency_estimate on Agent Card
    - supported_complexity_levels → Agent Card metadata
    """
    if card is None or manifest is None:
        return

    cap_specs = getattr(manifest, "capability_specs", None) or []
    if cap_specs:
        existing_skills = getattr(card, "skills", None) or []
        spec_skills = []
        for spec in cap_specs:
            try:
                from agentportcore.engine.protocol.a2a import A2AAgentSkill
                skill = A2AAgentSkill(
                    id=getattr(spec, "capability_key", ""),
                    name=getattr(spec, "description", getattr(spec, "capability_key", "")),
                    description=getattr(spec, "description", ""),
                    tags=list(getattr(spec, "tags", []) or []),
                )
                spec_skills.append(skill)
            except Exception:
                pass
        card.skills = list(existing_skills) + spec_skills

    pricing_tier = getattr(manifest, "effective_pricing_tier", None)
    if callable(pricing_tier):
        try:
            tier_obj = pricing_tier()
        except Exception:
            tier_obj = None
    else:
        tier_obj = pricing_tier

    if tier_obj is not None:
        metadata = getattr(card, "metadata", None) or {}
        metadata["cost_estimate_usd_per_run"] = getattr(tier_obj, "estimated_cost_per_run", lambda: 0.0)()
        metadata["avg_latency_ms"] = getattr(tier_obj, "avg_latency_ms", 2000.0)
        metadata["pricing_tier"] = getattr(tier_obj, "tier", "unknown")
        card.metadata = metadata

    complexity_levels = getattr(manifest, "supported_complexity_levels", None) or []
    if complexity_levels:
        metadata = getattr(card, "metadata", None) or {}
        metadata["supported_complexity_levels"] = list(complexity_levels)
        card.metadata = metadata

    logger.debug("A2A AgentCard enriched for slug=%s", getattr(manifest, "slug", "?"))


# ── MCP Tool Schema Enricher ────────────────────────────────

def enrich_mcp_tool(tool: Any, manifest: Any) -> None:
    """Phase 24 B: AgentManifest V2 → MCP Tool enrichment.

    - CapabilitySpec → MCP Tool input/outputSchema JSON Schema
    - PricingTier → MCP Tool cost_annotation (MCP 2026 spec)
    """
    if tool is None or manifest is None:
        return

    cap_specs = getattr(manifest, "capability_specs", None) or []
    if cap_specs and len(cap_specs) == 1:
        spec = cap_specs[0]
        tool.inputSchema = {
            "type": "object",
            "description": getattr(spec, "description", ""),
            "properties": getattr(spec, "input_schema", {}),
        }
        tool.outputSchema = getattr(spec, "output_schema", {"type": "string"})

    pricing_tier = getattr(manifest, "effective_pricing_tier", None)
    tier_obj = pricing_tier() if callable(pricing_tier) else pricing_tier

    if tier_obj is not None:
        annotations = getattr(tool, "annotations", None) or {}
        annotations["cost_usd_per_run"] = getattr(tier_obj, "estimated_cost_per_run", lambda: 0.0)()
        annotations["avg_latency_ms"] = getattr(tier_obj, "avg_latency_ms", 2000.0)
        tool.annotations = annotations

    logger.debug("MCP Tool enriched for agent slug=%s", getattr(manifest, "slug", "?"))


# ── AG-UI Event Mapper ───────────────────────────────────────

def map_reflection_to_agui_event(reflection: Any, run_id: str) -> Any | None:
    """Phase 24 C: WaveReflection → AG-UI custom event."""
    try:
        from agentportcore.engine.protocol.ag_ui import AGUIEvent

        return AGUIEvent(
            run_id=run_id,
            event_type="custom",
            data={
                "subtype": "self_reflection",
                "wave_index": getattr(reflection, "wave_index", 0),
                "iteration": getattr(reflection, "iteration", 0),
                "source": getattr(reflection, "source", "hybrid"),
                "suggested_action": getattr(reflection, "suggested_action", "CONTINUE"),
                "confidence": getattr(reflection, "confidence", 0.0),
                "issues_count": len(getattr(reflection, "issues", []) or []),
                "summary": getattr(reflection, "summary", ""),
            },
        )
    except Exception as exc:
        logger.debug("map_reflection_to_agui_event failed: %s", exc)
        return None


def map_compiler_report_to_agui_event(compiler_report: Any, run_id: str) -> Any | None:
    """Phase 24 C: PlanCompilationReport → AG-UI custom event."""
    try:
        from agentportcore.engine.protocol.ag_ui import AGUIEvent

        return AGUIEvent(
            run_id=run_id,
            event_type="custom",
            data={
                "subtype": "plan_compilation",
                "validated": getattr(compiler_report, "validated", False),
                "total_errors": getattr(compiler_report, "total_errors", 0),
                "total_warnings": getattr(compiler_report, "total_warnings", 0),
                "optimized_waves": getattr(compiler_report, "optimized_waves", 0),
                "total_cost_usd": getattr(compiler_report, "total_cost_usd", 0.0),
                "estimated_total_waves": getattr(compiler_report, "estimated_total_waves", 0),
            },
        )
    except Exception as exc:
        logger.debug("map_compiler_report_to_agui_event failed: %s", exc)
        return None


# ── ProtocolAligner 主入口 ───────────────────────────────────

class ProtocolAligner:
    """Phase 24: 协议对齐统一入口 — 消费 A2AAgentCard / MCP Tool / AG-UI Event."""

    def __init__(self) -> None:
        self._a2a_service: Any = None
        self._mcp_manager: Any = None

    def _get_enabled(self) -> bool:
        try:
            from agentportcore.engine.config.settings import get_settings
            return getattr(get_settings(), "protocol_alignment_enabled", True)
        except Exception:
            return True

    def _get_manifests(self) -> dict[str, Any]:
        try:
            from agentportcore.engine.agents.registry import agent_registry
            return getattr(agent_registry, "_manifests", {}) or {}
        except Exception:
            return {}

    def enrich_all(self) -> AlignmentReport:
        """Phase 24: 启动时对所有 A2A Agent Card + MCP Tool 做 Manifest V2 enrichment."""
        if not self._get_enabled():
            return AlignmentReport()

        report = AlignmentReport()
        manifests = self._get_manifests()

        try:
            from agentportcore.engine.protocol.a2a import a2a_service
            self._a2a_service = a2a_service
            cards = list(getattr(a2a_service, "_agent_cards", {}) or {}).values()
            for card in cards:
                slug = getattr(card, "agent_slug", None) or getattr(card, "name", None)
                manifest = manifests.get(slug) if slug else None
                if manifest is not None:
                    enrich_a2a_agent_card(card, manifest)
                    report.a2a_enriched_count += 1
        except Exception as exc:
            report.errors.append(f"A2A enrich failed: {exc}")

        try:
            from agentportcore.engine.protocol.mcp_server import mcp_server_manager
            self._mcp_manager = mcp_server_manager
            for tool in getattr(mcp_server_manager, "_tools", []) or []:
                slug = getattr(tool, "agent_slug", None)
                manifest = manifests.get(slug) if slug else None
                if manifest is not None:
                    enrich_mcp_tool(tool, manifest)
                    report.mcp_enriched_count += 1
        except Exception as exc:
            report.errors.append(f"MCP enrich failed: {exc}")

        report.agui_event_mappings = 2

        logger.info(
            "ProtocolAligner complete: a2a_enriched=%d, mcp_enriched=%d, agui_mappings=%d, errors=%d",
            report.a2a_enriched_count, report.mcp_enriched_count,
            report.agui_event_mappings, len(report.errors),
        )
        return report


_protocol_aligner: ProtocolAligner | None = None


def get_protocol_aligner() -> ProtocolAligner:
    global _protocol_aligner
    if _protocol_aligner is None:
        _protocol_aligner = ProtocolAligner()
    return _protocol_aligner
