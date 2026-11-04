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
    import agentportcore.engine.config.settings as cfg_mod
    monkeypatch.setattr(cfg_mod, "get_settings", lambda: fake)
    return fake


def _patch_complexity_evaluator(monkeypatch, level: str = "L3", confidence: float = 0.9, reasoning: str = "test") -> AsyncMock:
    import agentportcore.engine.orchestrator.complexity_evaluator as ce_mod
    mock_ev = AsyncMock()
    mock_ev.evaluate = AsyncMock(return_value=type("Assessment", (), {
        "level": level, "subtask_count": 3, "needs_parallel": False,
        "needs_reflection": False, "needs_deep_search": False,
        "target_agents": ["chatbot"], "reasoning": reasoning,
    })())
    monkeypatch.setattr(ce_mod, "ComplexityEvaluator", lambda: mock_ev)
    return mock_ev


def _agents():
    return [
        {"agent_id": "coder", "agent_slug": "coder", "description": "code", "capabilities": ["code"]},
        {"agent_id": "planner", "agent_slug": "planner", "description": "plan", "capabilities": ["plan"]},
    ]


@pytest.mark.asyncio
async def test_l3_complexity_disagreement_llm_wins(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=True)
    _patch_complexity_evaluator(monkeypatch, level="L3", confidence=0.92)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L4", 0.3))

    decision = await router.route("test query", available_agents=_agents())

    assert decision.complexity_level == "L3"
    assert decision.complexity_confidence >= 0.85
    assert decision.complexity_source == "llm"


@pytest.mark.asyncio
async def test_l4_complexity_hybrid_agreement(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=True)
    _patch_complexity_evaluator(monkeypatch, level="L4", confidence=0.80)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L4", 0.45))

    decision = await router.route("complex workflow", available_agents=_agents())

    assert decision.complexity_level == "L4"
    assert decision.complexity_source == "llm"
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
    """ComplexityEvaluator 抛异常 → fallback 到 _estimate_complexity_v2 → 返回合理值"""
    _patch_settings(monkeypatch, enable_llm_complexity=True)

    import agentportcore.engine.orchestrator.complexity_evaluator as ce_mod
    mock_ev = AsyncMock()
    mock_ev.evaluate = AsyncMock(side_effect=ConnectionError("LLM down"))
    monkeypatch.setattr(ce_mod, "ComplexityEvaluator", lambda: mock_ev)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L3", 0.4))

    decision = await router.route("llm should fail", available_agents=_agents())

    assert decision.complexity_level == "L3"
    assert decision.complexity_confidence == 0.4
    assert decision.complexity_source == "heuristic"


@pytest.mark.asyncio
async def test_route_decision_has_all_complexity_fields(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=True)

    import agentportcore.engine.orchestrator.complexity_evaluator as ce_mod
    mock_ev = AsyncMock()
    mock_ev.evaluate = AsyncMock(return_value=type("Assessment", (), {
        "level": "L3", "subtask_count": 3, "needs_parallel": False,
        "needs_reflection": False, "needs_deep_search": False,
        "target_agents": ["chatbot"], "reasoning": "test",
    })())
    monkeypatch.setattr(ce_mod, "ComplexityEvaluator", lambda: mock_ev)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L3", 0.72))

    decision = await router.route("mid complexity", available_agents=_agents())

    assert decision.complexity_level == "L3"
    assert decision.complexity_confidence >= 0.85
    assert decision.complexity_source == "llm"


@pytest.mark.asyncio
async def test_high_confidence_heuristic_skips_llm(monkeypatch):
    _patch_settings(monkeypatch, enable_llm_complexity=True)

    # ComplexityEvaluator mock — should be called since we removed the heuristic-shortcut
    import agentportcore.engine.orchestrator.complexity_evaluator as ce_mod
    mock_ev = AsyncMock()
    mock_ev.evaluate = AsyncMock(return_value=type("Assessment", (), {
        "level": "L3", "subtask_count": 3, "needs_parallel": False,
        "needs_reflection": False, "needs_deep_search": False,
        "target_agents": ["chatbot"], "reasoning": "test",
    })())
    monkeypatch.setattr(ce_mod, "ComplexityEvaluator", lambda: mock_ev)

    router = MetaAgentRouterV2()
    router._estimate_complexity_v2 = AsyncMock(return_value=("L3", 0.88))

    decision = await router.route("obviously complex", available_agents=_agents())

    assert decision.complexity_source == "llm"
    assert mock_ev.evaluate.await_count == 1