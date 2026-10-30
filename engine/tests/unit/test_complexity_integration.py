"""L3/L4 高复杂度场景端到端集成测试

验证链路: 启发式复杂度判定 → LLM 融合判定 → RouteDecision
覆盖字段: complexity_level / complexity_confidence / complexity_source
"""
from __future__ import annotations

import json
import pytest
from unittest.mock import AsyncMock, MagicMock

import agentportcore.engine.agents.router as router_mod
from agentportcore.engine.agents.router import MetaAgentRouterV2


def _patch_settings(monkeypatch, **overrides):
    defaults = {
        "router_strategy": "keyword",
        "enable_llm_complexity": True,
        "enable_instance_selector": False,
        "enable_llm_node_assign": False,
    }
    defaults.update(overrides)
    fake = MagicMock()
    for k, v in defaults.items():
        setattr(fake, k, v)
    monkeypatch.setattr(router_mod, "get_settings", lambda: fake)
    return fake


def _patch_llm_gateway(monkeypatch, response_text: str) -> AsyncMock:
    import agentportcore.engine.application.deps as deps_mod
    gw = AsyncMock()
    gw.invoke_text = AsyncMock(return_value=response_text)
    monkeypatch.setattr(deps_mod, "llm_gateway", gw)
    return gw


def _agents():
    return [
        {"agent_id": "coder", "agent_slug": "coder", "description": "code", "capabilities": ["code"]},
        {"agent_id": "planner", "agent_slug": "planner", "description": "plan", "capabilities": ["plan"]},
    ]


@pytest.mark.asyncio
async def test_l3_complexity_disagreement_llm_wins(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=True)
    _patch_llm_gateway(monkeypatch, json.dumps({"level": "L3", "confidence": 0.92, "reason": "multi-step"}))

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L4", 0.3))

    decision = await router.route("test query", available_agents=_agents())

    assert decision.complexity_level == "L3"
    assert decision.complexity_confidence >= 0.85
    assert decision.complexity_source == "llm"


@pytest.mark.asyncio
async def test_l4_complexity_hybrid_agreement(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=True)
    _patch_llm_gateway(monkeypatch, json.dumps({"level": "L4", "confidence": 0.80, "reason": "complex chain"}))

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L4", 0.45))

    decision = await router.route("complex workflow", available_agents=_agents())

    assert decision.complexity_level == "L4"
    assert decision.complexity_source == "hybrid"
    assert decision.complexity_confidence > 0.45


@pytest.mark.asyncio
async def test_llm_disabled_heuristic_only(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=False)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L4", 0.35))

    decision = await router.route("should not use llm", available_agents=_agents())

    assert decision.complexity_level == "L4"
    assert decision.complexity_source == "heuristic"


@pytest.mark.asyncio
async def test_llm_failure_fallback_graceful(monkeypatch):
    """LLM 调用抛异常 → _llm_complexity_judge fallback 到 L1/0.5 → 融合逻辑继续返回合理值"""
    _patch_settings(monkeypatch, enable_llm_complexity=True)

    import agentportcore.engine.application.deps as deps_mod
    gw = AsyncMock()
    gw.invoke_text = AsyncMock(side_effect=ConnectionError("LLM down"))
    monkeypatch.setattr(deps_mod, "llm_gateway", gw)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L3", 0.4))

    decision = await router.route("llm should fail", available_agents=_agents())

    assert gw.invoke_text.await_count == 1
    assert decision.complexity_level in ("L1", "L3")
    assert decision.complexity_confidence > 0
    assert decision.complexity_source in ("hybrid", "heuristic")


@pytest.mark.asyncio
async def test_route_decision_has_all_complexity_fields(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=False)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L3", 0.72))

    decision = await router.route("mid complexity", available_agents=_agents())

    assert decision.complexity_level == "L3"
    assert decision.complexity_confidence == 0.72
    assert decision.complexity_source == "heuristic"


@pytest.mark.asyncio
async def test_high_confidence_heuristic_skips_llm(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=True)

    import agentportcore.engine.application.deps as deps_mod
    gw = AsyncMock()
    gw.invoke_text = AsyncMock()
    monkeypatch.setattr(deps_mod, "llm_gateway", gw)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L3", 0.88))

    decision = await router.route("obviously complex", available_agents=_agents())

    assert decision.complexity_source == "heuristic"
    assert gw.invoke_text.await_count == 0