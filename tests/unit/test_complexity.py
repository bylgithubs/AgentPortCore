from __future__ import annotations

from agentportcore.engine.domain.dynamic.services.complexity_estimator import ComplexityEstimator


class TestComplexityEstimator:
    def test_l1_simple_greeting(self):
        estimator = ComplexityEstimator()
        result = estimator.assess("hi")
        assert result.level.value in ("L1", "L2")
        assert isinstance(result.confidence, float)

    def test_keyword_driven_l3(self):
        estimator = ComplexityEstimator()
        result = estimator.assess("帮我规划一下然后设计一个方案")
        assert result.level.value in ("L2", "L3")

    def test_plan_keyword_triggers_higher_level(self):
        estimator = ComplexityEstimator()
        result = estimator.assess("设计一个微服务架构并规划部署")
        assert result.level.value in ("L2", "L3", "L4")

    def test_result_has_reason(self):
        estimator = ComplexityEstimator()
        result = estimator.assess("搜索一下新闻然后总结")
        assert result.reason is not None
        assert len(result.reason) > 0
