from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agentportcore.engine.planning.plan_memory_service import PlanMemoryService


@pytest.fixture
def retriever() -> MagicMock:
    return MagicMock()


@pytest.fixture
def plan_learning() -> MagicMock:
    return MagicMock()


@pytest.fixture
def service(retriever: MagicMock) -> PlanMemoryService:
    return PlanMemoryService(retriever=retriever, min_similarity=0.55, top_k=3)


class TestSearch:
    @pytest.mark.asyncio
    async def test_empty_query_returns_defaults(self, service: PlanMemoryService):
        result = await service.search("")
        assert result["plan_memory"] is None
        assert result["recommended_skills"] is None
        assert result["recommended_agent_template"] is None
        assert result["success_rate_avg"] == 0.0
        assert result["similarity_scores"] == []

    @pytest.mark.asyncio
    async def test_whitespace_query_returns_defaults(self, service: PlanMemoryService):
        result = await service.search("   ")
        assert result["plan_memory"] is None

    @pytest.mark.asyncio
    async def test_filters_plans_below_threshold(self, service: PlanMemoryService, retriever: MagicMock):
        retriever.search = AsyncMock(return_value={
            "plans": [
                {"task_id": "t1", "similarity": 0.9, "success_rate": 0.8},
                {"task_id": "t2", "similarity": 0.3, "success_rate": 0.5},
            ]
        })
        result = await service.search("test query")
        assert len(result["plan_memory"]) == 1
        assert result["plan_memory"][0]["task_id"] == "t1"
        assert result["similarity_scores"] == [0.9]

    @pytest.mark.asyncio
    async def test_limits_to_top_k(self, service: PlanMemoryService, retriever: MagicMock):
        retriever.search = AsyncMock(return_value={
            "plans": [
                {"task_id": f"t{i}", "similarity": 0.9, "success_rate": 0.8}
                for i in range(5)
            ]
        })
        result = await service.search("test query")
        assert len(result["plan_memory"]) == 3

    @pytest.mark.asyncio
    async def test_success_rate_avg_calculated(self, service: PlanMemoryService, retriever: MagicMock):
        retriever.search = AsyncMock(return_value={
            "plans": [
                {"task_id": "t1", "similarity": 0.9, "success_rate": 0.8},
                {"task_id": "t2", "similarity": 0.8, "success_rate": 0.6},
            ]
        })
        result = await service.search("test query")
        assert result["success_rate_avg"] == pytest.approx(0.7, abs=0.001)

    @pytest.mark.asyncio
    async def test_retriever_failure_returns_empty(self, service: PlanMemoryService, retriever: MagicMock):
        retriever.search = AsyncMock(side_effect=RuntimeError("db down"))
        result = await service.search("test query")
        assert result["plan_memory"] is None

    @pytest.mark.asyncio
    async def test_recommended_skills_from_result(self, service: PlanMemoryService, retriever: MagicMock):
        retriever.search = AsyncMock(return_value={
            "plans": [],
            "recommended_skills": ["skill_a", "skill_b"],
        })
        result = await service.search("test query")
        assert result["recommended_skills"] == ["skill_a", "skill_b"]

    @pytest.mark.asyncio
    async def test_recommended_skills_from_plan_learning(
        self, service: PlanMemoryService, retriever: MagicMock, plan_learning: MagicMock
    ):
        service.plan_learning = plan_learning
        plan_learning.recommend_skills = AsyncMock(return_value=["skill_x"])
        plan_learning.recommend_agent_template = AsyncMock(return_value={"name": "agent"})
        retriever.search = AsyncMock(return_value={"plans": []})
        result = await service.search("写代码")
        assert result["recommended_skills"] == ["skill_x"]
        assert result["recommended_agent_template"] == {"name": "agent"}

    @pytest.mark.asyncio
    async def test_embedder_called_and_cached(self, retriever: MagicMock):
        embedder = MagicMock(return_value=[0.1, 0.2, 0.3])
        service = PlanMemoryService(retriever=retriever, embedder=embedder)
        retriever.search = AsyncMock(return_value={"plans": []})
        await service.search("test query")
        await service.search("test query")
        embedder.assert_called_once()


class TestWriteFeedback:
    @pytest.mark.asyncio
    async def test_skipped_when_no_plan_learning(self, service: PlanMemoryService):
        await service.write_feedback(plan_id="p1", success=True)

    @pytest.mark.asyncio
    async def test_delegates_to_plan_learning(
        self, service: PlanMemoryService, plan_learning: MagicMock
    ):
        service.plan_learning = plan_learning
        plan_learning._complete_feedback = AsyncMock()
        await service.write_feedback(
            plan_id="p1", success=True, actual_steps=3, expected_steps=5,
            error_type=None, agent_used="coder", task_type="coding",
        )
        plan_learning._complete_feedback.assert_called_once()
        state = plan_learning._complete_feedback.call_args[0][0]
        assert state["success"] is True
        assert state["step_count"] == 3

    @pytest.mark.asyncio
    async def test_handles_plan_learning_exception(
        self, service: PlanMemoryService, plan_learning: MagicMock
    ):
        service.plan_learning = plan_learning
        plan_learning._complete_feedback = AsyncMock(side_effect=RuntimeError("fail"))
        await service.write_feedback(plan_id="p1", success=True)


class TestCollectDeviation:
    def test_all_tasks_executed(self):
        plan = {"tasks": [{"task_id": "t1"}, {"task_id": "t2"}]}
        result = PlanMemoryService.collect_plan_execution_deviation(plan, ["t1", "t2"])
        assert result["completion_rate"] == 1.0
        assert result["skipped_tasks"] == []
        assert result["extra_tasks"] == []

    def test_partial_execution(self):
        plan = {"tasks": [{"task_id": "t1"}, {"task_id": "t2"}, {"task_id": "t3"}]}
        result = PlanMemoryService.collect_plan_execution_deviation(plan, ["t1"])
        assert result["completion_rate"] == pytest.approx(1 / 3, abs=0.001)
        assert result["skipped_tasks"] == ["t2", "t3"]

    def test_extra_tasks_executed(self):
        plan = {"tasks": [{"task_id": "t1"}]}
        result = PlanMemoryService.collect_plan_execution_deviation(plan, ["t1", "t_extra"])
        assert result["extra_tasks"] == ["t_extra"]

    def test_empty_plan(self):
        result = PlanMemoryService.collect_plan_execution_deviation({}, [])
        assert result["expected_task_count"] == 0
        assert result["completion_rate"] == 0.0

    def test_non_dict_plan(self):
        result = PlanMemoryService.collect_plan_execution_deviation("not a dict", ["t1"])
        assert result["expected_task_count"] == 0


class TestEmbedCache:
    def test_local_cache_get_set(self, service: PlanMemoryService):
        service._embed_cache_set("key1", [1.0, 2.0])
        assert service._embed_cache_get("key1") == [1.0, 2.0]

    def test_local_cache_miss(self, service: PlanMemoryService):
        assert service._embed_cache_get("nonexistent") is None

    def test_redis_cache_get(self):
        redis = MagicMock()
        redis.get.return_value = '{"v": [0.5, 0.6]}'
        service = PlanMemoryService(retriever=MagicMock(), redis_client=redis)
        assert service._embed_cache_get("key1") == [0.5, 0.6]

    def test_redis_cache_set(self):
        redis = MagicMock()
        service = PlanMemoryService(retriever=MagicMock(), redis_client=redis)
        service._embed_cache_set("key1", [0.5, 0.6])
        redis.setex.assert_called_once()

    @pytest.mark.asyncio
    async def test_safe_embed_sync(self):
        embedder = MagicMock(return_value=[0.1, 0.2])
        service = PlanMemoryService(retriever=MagicMock(), embedder=embedder)
        result = await service._safe_embed("test")
        assert result == [0.1, 0.2]

    @pytest.mark.asyncio
    async def test_safe_embed_async(self):
        async def async_embed(text):
            return [0.3, 0.4]

        service = PlanMemoryService(retriever=MagicMock(), embedder=async_embed)
        result = await service._safe_embed("test")
        assert result == [0.3, 0.4]

    @pytest.mark.asyncio
    async def test_safe_embed_no_embedder(self):
        service = PlanMemoryService(retriever=MagicMock())
        assert await service._safe_embed("test") is None


class TestInferTaskType:
    def test_coding_query(self):
        assert PlanMemoryService._infer_task_type("写代码实现功能", None) == "coding"

    def test_analysis_query(self):
        assert PlanMemoryService._infer_task_type("分析数据", None) == "analysis"

    def test_complex_query(self):
        assert PlanMemoryService._infer_task_type("do something", "L3") == "complex"

    def test_general_query(self):
        assert PlanMemoryService._infer_task_type("hello world", None) == "general"