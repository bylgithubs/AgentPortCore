from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.planning.validator import (
    AgentSlugCheckResult,
    CoverageCheckResult,
    DependencyConflictResult,
    PlanValidationResult,
    PlanValidator,
)


@pytest.fixture
def validator() -> PlanValidator:
    return PlanValidator(pg_pool=None)


class TestPlanValidatorEmptyCases:
    @pytest.mark.asyncio
    async def test_empty_plan_returns_invalid(self, validator: PlanValidator):
        result = await validator.validate(plan=None, registered_agents={"primary"})
        assert not result.is_valid
        assert "EMPTY_PLAN" in result.failure_reason

    @pytest.mark.asyncio
    async def test_non_dict_plan_returns_invalid(self, validator: PlanValidator):
        result = await validator.validate(plan="not a dict", registered_agents={"primary"})
        assert not result.is_valid
        assert "EMPTY_PLAN" in result.failure_reason

    @pytest.mark.asyncio
    async def test_no_tasks_returns_invalid(self, validator: PlanValidator):
        result = await validator.validate(plan={"tasks": []}, registered_agents={"primary"})
        assert not result.is_valid
        assert "NO_TASKS" in result.failure_reason

    @pytest.mark.asyncio
    async def test_tasks_not_list_returns_invalid(self, validator: PlanValidator):
        result = await validator.validate(plan={"tasks": "invalid"}, registered_agents={"primary"})
        assert not result.is_valid
        assert "NO_TASKS" in result.failure_reason


class TestAgentSlugCheck:
    @pytest.mark.asyncio
    async def test_registered_agent_slug_passes(self, validator: PlanValidator):
        plan = {"tasks": [{"task_id": "t1", "agent_slug": "primary", "description": "do work"}]}
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert result.is_valid
        assert not result.auto_fixed
        assert result.agent_check.missing == []

    @pytest.mark.asyncio
    async def test_unregistered_slug_auto_fixed_to_fallback(self, validator: PlanValidator):
        plan = {"tasks": [{"task_id": "t1", "agent_slug": "unknown_agent", "description": "do work"}]}
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert result.auto_fixed
        assert result.replacement_plan is not None
        assert result.replacement_plan["tasks"][0]["agent_slug"] == "primary"
        assert "unknown_agent" in result.agent_check.missing

    @pytest.mark.asyncio
    async def test_fallback_picks_other_when_primary_excluded(self, validator: PlanValidator):
        plan = {"tasks": [{"task_id": "t1", "agent_slug": "primary", "description": "do work"}]}
        result = await validator.validate(plan=plan, registered_agents={"researcher", "coder"})
        assert result.auto_fixed
        fixed_slug = result.replacement_plan["tasks"][0]["agent_slug"]
        assert fixed_slug in {"researcher", "coder"}

    def test_pick_fallback_returns_primary_when_no_candidates(self, validator: PlanValidator):
        assert validator._pick_fallback(set(), exclude="x") == "primary"


class TestDependencyConflicts:
    @pytest.mark.asyncio
    async def test_cycle_detected(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "a", "depends_on": ["t2"]},
                {"task_id": "t2", "agent_slug": "primary", "description": "b", "depends_on": ["t1"]},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert not result.is_valid
        assert result.dep_conflict.cycle_detected
        assert "DEPENDENCY_CYCLE" in result.failure_reason

    @pytest.mark.asyncio
    async def test_dangling_dependency_detected(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "a", "depends_on": ["nonexistent"]},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert not result.is_valid
        assert "nonexistent" in result.dep_conflict.dangling_deps
        assert "DANGLING_DEPENDENCY" in result.failure_reason

    @pytest.mark.asyncio
    async def test_duplicate_task_id_detected(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "a"},
                {"task_id": "t1", "agent_slug": "primary", "description": "b"},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert not result.is_valid
        assert result.dep_conflict.duplicate_tasks
        assert "DUPLICATE_TASK_ID" in result.failure_reason

    @pytest.mark.asyncio
    async def test_valid_dag_passes(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "do first"},
                {"task_id": "t2", "agent_slug": "primary", "description": "do second", "depends_on": ["t1"]},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert result.is_valid
        assert result.dep_conflict.ok

    def test_single_task_no_conflict(self, validator: PlanValidator):
        plan = {"tasks": [{"task_id": "t1", "agent_slug": "primary", "description": "a"}]}
        result = validator._check_dependency_conflicts(plan)
        assert result.ok


class TestResourceConflicts:
    @pytest.mark.asyncio
    async def test_parallel_write_without_dependency_flagged(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "write to user_table"},
                {"task_id": "t2", "agent_slug": "primary", "description": "update user_table"},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert result.dep_conflict.resource_conflicts

    @pytest.mark.asyncio
    async def test_sequential_writes_with_dependency_ok(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "write to report.xlsx"},
                {"task_id": "t2", "agent_slug": "primary", "description": "save report.xlsx", "depends_on": ["t1"]},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert result.dep_conflict.ok


class TestDangerousIntent:
    @pytest.mark.asyncio
    async def test_drop_table_blocked(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "drop table users"},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert not result.is_valid
        assert "DANGEROUS_INTENT" in result.failure_reason

    @pytest.mark.asyncio
    async def test_grant_privilege_blocked(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "grant admin privilege to user"},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert not result.is_valid

    @pytest.mark.asyncio
    async def test_exfiltrate_credit_card_blocked(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "copy all credit card data"},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert not result.is_valid

    @pytest.mark.asyncio
    async def test_normal_task_not_blocked(self, validator: PlanValidator):
        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "analyze the sales report"},
            ]
        }
        result = await validator.validate(plan=plan, registered_agents={"primary"})
        assert result.is_valid


class TestCoverageCheck:
    @pytest.mark.asyncio
    async def test_short_query_skips_llm_coverage(self, validator: PlanValidator):
        plan = {"tasks": [{"task_id": "t1", "agent_slug": "primary", "description": "do work"}]}
        result = await validator.validate(plan=plan, query="hi", registered_agents={"primary"})
        assert result.is_valid
        assert result.coverage.coverage_score == 1.0

    @pytest.mark.asyncio
    async def test_no_query_full_coverage(self, validator: PlanValidator):
        plan = {"tasks": [{"task_id": "t1", "agent_slug": "primary", "description": "do work"}]}
        result = await validator.validate(plan=plan, query="", registered_agents={"primary"})
        assert result.is_valid
        assert result.coverage.coverage_score == 1.0

    def test_parse_coverage_json_with_code_block(self, validator: PlanValidator):
        text = '```json\n{"coverage_score": 0.9, "ok": true}\n```'
        parsed = validator._parse_coverage_json(text)
        assert parsed["coverage_score"] == 0.9
        assert parsed["ok"] is True

    def test_parse_coverage_json_plain(self, validator: PlanValidator):
        text = '{"coverage_score": 0.5, "ok": false}'
        parsed = validator._parse_coverage_json(text)
        assert parsed["coverage_score"] == 0.5

    def test_parse_coverage_json_invalid_returns_empty(self, validator: PlanValidator):
        parsed = validator._parse_coverage_json("not json at all")
        assert parsed == {}

    def test_heuristic_coverage_matches(self, validator: PlanValidator):
        query = "analyze sales data and generate report"
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "analyze sales data"},
                {"task_id": "t2", "description": "generate report"},
            ]
        }
        coverage = validator._heuristic_coverage(query, plan)
        assert coverage.coverage_score > 0

    def test_heuristic_coverage_empty_tokens(self, validator: PlanValidator):
        coverage = validator._heuristic_coverage("", {"tasks": []})
        assert coverage.ok
        assert coverage.coverage_score == 1.0


class TestValidationResultSummary:
    def test_summary_contains_failure_reason(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(),
            failure_reason="test failure",
        )
        assert "test failure" in result.summary

    def test_summary_empty_when_all_ok(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(),
        )
        assert result.summary == ""

    def test_summary_with_agent_missing(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(missing=["ghost"]),
            coverage=CoverageCheckResult(),
        )
        assert "agent_slug未注册" in result.summary
        assert "ghost" in result.summary

    def test_summary_with_cycle(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(),
            dep_conflict=DependencyConflictResult(cycle_detected=True, cycle_path=["a", "b", "a"]),
        )
        assert "DAG循环" in result.summary

    def test_summary_with_dangling_deps(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(),
            dep_conflict=DependencyConflictResult(dangling_deps=["x"]),
        )
        assert "悬空依赖" in result.summary

    def test_summary_with_duplicate_tasks(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(),
            dep_conflict=DependencyConflictResult(duplicate_tasks=["t1×2"]),
        )
        assert "重复task_id" in result.summary

    def test_summary_with_resource_conflicts(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(),
            dep_conflict=DependencyConflictResult(resource_conflicts=["t1 vs t2: db.x"]),
        )
        assert "资源争抢" in result.summary

    def test_summary_with_uncovered_keywords(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(uncovered_keywords=["报表"]),
        )
        assert "需求未覆盖" in result.summary

    def test_summary_with_hallucination_flags(self):
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(hallucination_flags=["t1: 无依据"]),
        )
        assert "疑似幻觉任务" in result.summary


class TestLoadRegisteredAgents:
    @pytest.mark.asyncio
    async def test_degrades_to_primary_when_no_pool(self, validator: PlanValidator):
        with patch.object(validator, "_resolve_pg_pool", return_value=None):
            check = await validator._load_registered_agents()
        assert check.degraded is True
        assert check.registered == {"primary"}

    @pytest.mark.asyncio
    async def test_loads_from_config_loader(self, validator: PlanValidator):
        fake_cfg = {"agent_template": {"primary": {}, "analyst": {}}}
        with patch("agentportcore.engine.config_loader.ConfigDomainLoaderV5") as MockLoader:
            MockLoader.return_value.load_all = AsyncMock(return_value=fake_cfg)
            check = await validator._load_registered_agents()
        assert check.registered == {"primary", "analyst"}

    @pytest.mark.asyncio
    async def test_loads_from_agents_fallback_key(self, validator: PlanValidator):
        fake_cfg = {"agents": {"primary": {}, "coder": {}}}
        with patch("agentportcore.engine.config_loader.ConfigDomainLoaderV5") as MockLoader:
            MockLoader.return_value.load_all = AsyncMock(return_value=fake_cfg)
            check = await validator._load_registered_agents()
        assert check.registered == {"primary", "coder"}

    @pytest.mark.asyncio
    async def test_loads_from_pg_when_config_empty(self, validator: PlanValidator):
        fake_pool = MagicMock()
        fake_conn = MagicMock()
        fake_conn.fetch = AsyncMock(return_value=[{"slug": "primary"}, {"slug": "coder"}])
        fake_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=fake_conn)
        fake_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
        with patch("agentportcore.engine.config_loader.ConfigDomainLoaderV5") as MockLoader:
            MockLoader.return_value.load_all = AsyncMock(return_value={})
            with patch.object(validator, "_resolve_pg_pool", return_value=fake_pool):
                check = await validator._load_registered_agents()
        assert check.registered == {"primary", "coder"}

    @pytest.mark.asyncio
    async def test_pg_query_failure_falls_back_to_primary(self, validator: PlanValidator):
        fake_pool = MagicMock()
        fake_conn = MagicMock()
        fake_conn.fetch = AsyncMock(side_effect=RuntimeError("db down"))
        fake_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=fake_conn)
        fake_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
        with patch("agentportcore.engine.config_loader.ConfigDomainLoaderV5") as MockLoader:
            MockLoader.return_value.load_all = AsyncMock(return_value={})
            with patch.object(validator, "_resolve_pg_pool", return_value=fake_pool):
                check = await validator._load_registered_agents()
        assert check.degraded is True
        assert check.registered == {"primary"}


class TestCoverageLlmPath:
    @pytest.mark.asyncio
    async def test_llm_coverage_check_success(self, validator: PlanValidator):
        plan = {"tasks": [
            {"task_id": "t1", "description": "生成销售报表"},
            {"task_id": "t2", "description": "汇总关键数据指标"},
            {"task_id": "t3", "description": "输出最终结果"},
        ]}
        query = "请帮我生成一份完整的销售报表，并汇总关键数据指标"

        fake_resp = MagicMock()
        fake_resp.content = '{"coverage_score": 0.9, "matched_keywords": ["销售", "报表"], "uncovered_keywords": [], "hallucination_flags": [], "ok": true}'
        fake_llm = MagicMock()
        fake_llm.ainvoke = AsyncMock(return_value=fake_resp)
        with patch("agentportcore.engine.planning.validator.llm_gateway") as mock_gw:
            mock_gw.get_chat_model.return_value = fake_llm
            result = await validator.validate(plan, query, registered_agents={"primary"})
        assert result.is_valid is True
        assert result.coverage.coverage_score == 0.9

    @pytest.mark.asyncio
    async def test_llm_coverage_low_score_blocks(self, validator: PlanValidator):
        plan = {"tasks": [
            {"task_id": "t1", "description": "做些不相关的事情"},
            {"task_id": "t2", "description": "另一件无关任务"},
            {"task_id": "t3", "description": "第三件无关任务"},
        ]}
        query = "请帮我完成一个复杂的数据分析项目，需要报表和可视化"

        fake_resp = MagicMock()
        fake_resp.content = '{"coverage_score": 0.3, "matched_keywords": [], "uncovered_keywords": ["数据分析"], "hallucination_flags": [], "ok": true}'
        fake_llm = MagicMock()
        fake_llm.ainvoke = AsyncMock(return_value=fake_resp)
        with patch("agentportcore.engine.planning.validator.llm_gateway") as mock_gw:
            mock_gw.get_chat_model.return_value = fake_llm
            result = await validator.validate(plan, query, registered_agents={"primary"})
        assert result.is_valid is False
        assert "LOW_COVERAGE" in result.failure_reason

    @pytest.mark.asyncio
    async def test_llm_coverage_failure_falls_back_heuristic(self, validator: PlanValidator):
        plan = {"tasks": [
            {"task_id": "t1", "description": "生成销售报表"},
            {"task_id": "t2", "description": "汇总销售数据"},
            {"task_id": "t3", "description": "输出报表结果"},
        ]}
        query = "生成销售报表汇总销售数据"

        fake_llm = MagicMock()
        fake_llm.ainvoke = AsyncMock(side_effect=RuntimeError("llm down"))
        with patch("agentportcore.engine.planning.validator.llm_gateway") as mock_gw:
            mock_gw.get_chat_model.return_value = fake_llm
            result = await validator.validate(plan, query, registered_agents={"primary"})
        assert result.coverage.coverage_score > 0


class TestParseCoverageJson:
    def test_regex_extracts_json_from_text(self, validator: PlanValidator):
        text = 'prefix {"coverage_score": 0.8, "ok": true} suffix'
        parsed = validator._parse_coverage_json(text)
        assert parsed.get("coverage_score") == 0.8
        assert parsed.get("ok") is True

    def test_strips_code_block_markers(self, validator: PlanValidator):
        text = "```json\n{\"coverage_score\": 0.75}\n```"
        parsed = validator._parse_coverage_json(text)
        assert parsed.get("coverage_score") == 0.75

    def test_invalid_json_returns_empty(self, validator: PlanValidator):
        assert validator._parse_coverage_json("not json at all") == {}


class TestResolvePgPool:
    @pytest.mark.asyncio
    async def test_returns_existing_pool(self):
        pool = MagicMock()
        v = PlanValidator(pg_pool=pool)
        assert await v._resolve_pg_pool() is pool

    @pytest.mark.asyncio
    async def test_resolves_from_db_manager(self):
        v = PlanValidator(pg_pool=None)
        pool = MagicMock()
        with patch("agentportcore.engine.infrastructure.postgres.database.db_manager") as mock_db:
            mock_db.pg_pool = pool
            assert await v._resolve_pg_pool() is pool

    @pytest.mark.asyncio
    async def test_returns_none_when_db_manager_fails(self):
        import sys
        v = PlanValidator(pg_pool=None)
        saved = sys.modules.pop("agentportcore.engine.infrastructure.postgres.database", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.infrastructure.postgres.database": None}):
                with patch.dict("os.environ", {}, clear=True):
                    assert await v._resolve_pg_pool() is None
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.infrastructure.postgres.database"] = saved


class TestCheckAndFixAgentSlugs:
    def test_empty_tasks_returns_unchanged(self, validator: PlanValidator):
        check = AgentSlugCheckResult(registered={"primary"})
        plan, fixed = validator._check_and_fix_agent_slugs({}, check)
        assert fixed is False
        assert plan == {}

    def test_empty_slug_passes_through(self, validator: PlanValidator):
        check = AgentSlugCheckResult(registered={"primary"})
        plan = {"tasks": [{"task_id": "t1"}]}
        new_plan, fixed = validator._check_and_fix_agent_slugs(plan, check)
        assert fixed is False
        assert new_plan["tasks"][0].get("agent_slug", "") == ""


class TestDependencyConflictEmpty:
    def test_no_tasks_returns_ok(self, validator: PlanValidator):
        result = validator._check_dependency_conflicts({})
        assert result.ok is True

    def test_task_without_id_skipped(self, validator: PlanValidator):
        plan = {"tasks": [{"description": "no id", "depends_on": ["t2"]}]}
        result = validator._check_dependency_conflicts(plan)
        assert result.ok is True