import pytest
from agentportcore.engine.domain.dynamic.services.complexity_estimator import ComplexityEstimator
from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel


@pytest.fixture
def estimator() -> ComplexityEstimator:
    return ComplexityEstimator()


class TestComplexityEstimator:
    def test_simple_question(self, estimator: ComplexityEstimator) -> None:
        result = estimator.assess("what is the weather today")
        assert result.level == ComplexityLevel.L1_SIMPLE
        assert result.confidence > 0

    def test_comparison_query(self, estimator: ComplexityEstimator) -> None:
        result = estimator.assess("compare FastAPI vs Flask for production use")
        assert result.level == ComplexityLevel.L2_MODERATE
        assert result.estimated_subtasks >= 2

    def test_planning_query(self, estimator: ComplexityEstimator) -> None:
        result = estimator.assess("help me plan a complete architecture for a multi-agent system")
        assert result.level == ComplexityLevel.L3_COMPLEX
        assert result.need_verification or result.estimated_subtasks >= 3

    def test_orchestration_query(self, estimator: ComplexityEstimator) -> None:
        result = estimator.assess("orchestrate multiple agents to do end-to-end research and reporting")
        assert result.level == ComplexityLevel.L4_ADVANCED

    def test_empty_query_defaults_l1(self, estimator: ComplexityEstimator) -> None:
        result = estimator.assess("")
        assert result.level == ComplexityLevel.L1_SIMPLE

    def test_chinese_query(self, estimator: ComplexityEstimator) -> None:
        result = estimator.assess("帮我规划一个多 agent 系统的架构设计方案")
        assert result.level.value in ("L2", "L3", "L4")
