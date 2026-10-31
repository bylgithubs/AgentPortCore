"""Phase 15: DynamicExecutionModeClassifier 单元测试.

关键:
  classify(node: Any, blackboard=None, session=None) — node 必须是带 node_id 属性的对象
  DynamicModeDecision 只有三个字段: mode, reason, confidence (没有 node_id/is_change)
  record_node_result(node_id, latency_ms=0.0, error=False)
  instance() 单例
"""
from __future__ import annotations

import pytest

from agentportcore.engine.domain.dynamic.services.dynamic_execution_mode import (
    DynamicExecutionModeClassifier,
    DynamicModeDecision,
)


class _FakeNode:
    def __init__(self, node_id: str, execution_mode: str | None = None, depends_on: list[str] | None = None) -> None:
        self.node_id = node_id
        self.execution_mode = execution_mode
        self.depends_on = depends_on or []


class TestDynamicModeDecisionEntity:
    def test_three_fields(self):
        d = DynamicModeDecision(mode="ISOLATED", reason="test", confidence=0.8)
        assert d.mode == "ISOLATED"
        assert d.reason == "test"
        assert d.confidence == 0.8

    def test_defaults(self):
        d = DynamicModeDecision()
        assert d.mode == "ISOLATED"
        assert d.reason == ""
        assert d.confidence == 0.5


@pytest.fixture()
def classifier() -> DynamicExecutionModeClassifier:
    return DynamicExecutionModeClassifier()


class TestDynamicExecutionModeClassifier:
    def test_record_node_result(self, classifier):
        classifier.record_node_result("node-a", latency_ms=50.0, error=False)
        classifier.record_node_result("node-a", latency_ms=200.0, error=True)
        hist = classifier._history
        assert "node-a" in hist.node_latency_ms
        assert hist.node_error_count.get("node-a", 0) >= 1

    @pytest.mark.asyncio
    async def test_classify_returns_decision(self, classifier):
        node = _FakeNode("node-z")
        decision = await classifier.classify(node)
        assert isinstance(decision, DynamicModeDecision)
        assert decision.mode in ("ISOLATED", "COLLABORATIVE", "FEDERATED", "HANDOFF", "CONDITIONAL")
        assert 0.0 <= decision.confidence <= 1.0

    @pytest.mark.asyncio
    async def test_classify_with_current_mode(self, classifier):
        node = _FakeNode("node-p", execution_mode="FEDERATED")
        decision = await classifier.classify(node)
        assert decision.mode in ("ISOLATED", "COLLABORATIVE", "FEDERATED", "HANDOFF", "CONDITIONAL")

    @pytest.mark.asyncio
    async def test_classify_with_deps(self, classifier):
        node = _FakeNode("node-q", execution_mode="COLLABORATIVE", depends_on=["a", "b", "c"])
        decision = await classifier.classify(node)
        assert isinstance(decision, DynamicModeDecision)

    def test_instance_singleton(self):
        c1 = DynamicExecutionModeClassifier.instance()
        c2 = DynamicExecutionModeClassifier.instance()
        assert c1 is c2