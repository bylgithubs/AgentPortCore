"""双核心六边形架构 (DCHA) Layer 1 领域核心端到端集成测试

链路: Permission RBAC → DagPlanBuilder(复杂度驱动) → LangGraph Wave + checkpoint
      → Intervention(eval_engine + HumanReviewQueue) → DataModel CRUD
"""

from __future__ import annotations

import time

import pytest
from agentportcore.engine.domain.dynamic import DynamicPortBundle, get_dynamic_bundle
from agentportcore.engine.domain.stable import CoreFacade, get_core_facade


@pytest.fixture
def facade() -> CoreFacade:
    return get_core_facade()


@pytest.fixture
def bundle() -> DynamicPortBundle:
    return get_dynamic_bundle()


class TestStableDomainAccessControl:
    def test_admin_overrides_all_guards(self, facade: CoreFacade):
        facade.permission.set_role("root", "admin")
        assert facade.permission.check("root", "drop", "user_db") is True
        assert facade.permission.check("root", "configure", "system") is True
        assert facade.permission.check("root", "delete", "cost_data") is True

    def test_agent_restricted_from_sensitive_resources(self, facade: CoreFacade):
        facade.permission.set_role("worker", "agent")
        assert facade.permission.check("worker", "read", "kb") is True
        assert facade.permission.check("worker", "run", "sandbox") is True
        assert facade.permission.check("worker", "delete", "user_db") is False
        assert facade.permission.check("worker", "configure", "system") is False

    def test_user_resource_isolation(self, facade: CoreFacade):
        facade.permission.set_role("alice", "user")
        assert facade.permission.check("alice", "read", "kb") is True
        assert facade.permission.check("alice", "write", "kb") is False
        assert facade.permission.check("alice", "read", "public") is True
        assert facade.permission.check("alice", "read", "cost_data") is False

    def test_guest_readonly_public_only(self, facade: CoreFacade):
        facade.permission.set_role("anon", "guest")
        assert facade.permission.check("anon", "read", "public") is True
        assert facade.permission.check("anon", "read", "kb") is False
        assert facade.permission.check("anon", "run", "sandbox") is False


class TestDataModelCRUD:
    @pytest.mark.asyncio
    async def test_full_cycle_with_query(self, facade: CoreFacade):
        ns = "it_session_a"
        await facade.data_model.save(ns, "item_1", {"score": 0.8, "tag": "alpha"})
        await facade.data_model.save(ns, "item_2", {"score": 0.5, "tag": "beta"})
        await facade.data_model.save(ns, "item_3", {"score": 0.9, "tag": "alpha"})

        got = await facade.data_model.get(ns, "item_1")
        assert got == {"score": 0.8, "tag": "alpha"}

        all_items = await facade.data_model.list(ns)
        assert len(all_items) == 3

        alpha = await facade.data_model.query(ns, {"tag": "alpha"})
        assert len(alpha) == 2

        await facade.data_model.delete(ns, "item_2")
        remaining = await facade.data_model.list(ns)
        assert len(remaining) == 2


class TestLangGraphWaveParallel:
    @pytest.mark.asyncio
    async def test_complexity_driven_waves(self, bundle: DynamicPortBundle):
        await bundle.planning.build_graph("你好", [{"slug": "r"}])
        moderate = await bundle.planning.build_graph("整理信息", [{"slug": "r"}, {"slug": "a"}])
        complex_plan = await bundle.planning.build_graph(
            "多步骤研究报告", [{"slug": "r"}, {"slug": "a"}, {"slug": "b"}, {"slug": "c"}]
        )

        assert len(moderate.waves) >= 1
        assert len(complex_plan.waves) >= len(moderate.waves)
        assert len(complex_plan.nodes) >= len(moderate.nodes)

    @pytest.mark.asyncio
    async def test_execute_produces_trace_and_checkpoint(self, bundle: DynamicPortBundle):
        plan = await bundle.planning.build_graph("集成测试执行", [{"slug": "exec"}])
        result = await bundle.planning.execute_plan(plan, {"session_id": "it_thread_001"})

        trace = result["execution_trace"]
        assert trace["checkpoint_thread_id"] == "it_thread_001"
        assert trace["node_count"] >= 1
        assert trace["failed_node_count"] == 0
        assert len(trace["trace_entries"]) >= trace["node_count"]
        assert trace["total_duration_ms"] > 0
        assert result["waves_count"] >= 1

    @pytest.mark.asyncio
    async def test_wave_parallel_result_structure(self, bundle: DynamicPortBundle):
        plan = await bundle.planning.build_graph("并行测试", [{"slug": "p1"}, {"slug": "p2"}])
        result = await bundle.planning.execute_plan(plan, {"session_id": "parallel_t1"})

        assert "plan_type" in result
        assert result["plan_type"] == "langgraph_wave_parallel"
        assert isinstance(result["waves"], list)
        assert "step_results" in result["state"]


class TestInterventionEvaluationChain:
    @pytest.mark.asyncio
    async def test_l1_rule_match_returns_pass(self, bundle: DynamicPortBundle):
        r = await bundle.intervention.evaluate({"query": "q", "result": "y" * 200}, level="l1")
        assert r["level"] == "l1"
        assert r["status"] in ("pass", "fail")
        assert 0 <= r["score"] <= 1

    @pytest.mark.asyncio
    async def test_l3_triggers_human_review_queue(self, bundle: DynamicPortBundle):
        r = await bundle.intervention.evaluate({"query": "q", "result": "y" * 300}, level="l3")
        assert r["level"] == "l3"
        assert "l3_ticket_id" in r
        assert r["l3_human_review_status"] == "submitted"

    @pytest.mark.asyncio
    async def test_all_level_returns_human_ticket(self, bundle: DynamicPortBundle):
        r = await bundle.intervention.evaluate({"query": "q", "result": "x"}, level="all")
        assert "l3_ticket_id" in r
        assert r["l3_human_review_status"] == "submitted"


class TestCollaborationFederation:
    @pytest.mark.asyncio
    async def test_weighted_consensus_aggregates(self, bundle: DynamicPortBundle):
        proposals = [
            {"score": 0.8},
            {"score": 0.6},
            {"score": 0.9},
        ]
        weights = {"0": 1.0, "1": 0.5, "2": 2.0}
        consensus = await bundle.collaboration.weighted_consensus(proposals, weights)
        assert 0 <= consensus <= 1
        assert consensus > 0


class TestFullHexagonPipeline:
    @pytest.mark.asyncio
    async def test_rbac_plan_execute_eval_persist(self):
        facade = get_core_facade()
        bundle = get_dynamic_bundle()

        facade.permission.set_role("sre", "admin")
        assert facade.permission.check("sre", "execute", "all") is True

        plan = await bundle.planning.build_graph("六边形端到端测试", [{"slug": "r"}, {"slug": "a"}, {"slug": "b"}])
        exec_result = await bundle.planning.execute_plan(plan, {"session_id": "hexagon_e2e_001"})
        assert exec_result["execution_trace"]["node_count"] >= 1
        assert exec_result["execution_trace"]["failed_node_count"] == 0

        eval_r = await bundle.intervention.evaluate(
            {"query": "hexagon_e2e", "result": str(exec_result["execution_trace"])[:500]}, level="l2"
        )
        assert 0 <= eval_r["score"] <= 1

        await facade.data_model.save(
            "hexagon_results",
            "e2e_001",
            {
                "waves_count": exec_result["waves_count"],
                "eval_score": eval_r["score"],
                "status": exec_result["execution_trace"]["failed_node_count"],
            },
        )
        stored = await facade.data_model.get("hexagon_results", "e2e_001")
        assert stored["waves_count"] == exec_result["waves_count"]
        assert stored["eval_score"] == eval_r["score"]


class TestQuotaMultiDimension:
    @pytest.mark.asyncio
    async def test_multi_dimension_check(self, facade: CoreFacade):
        facade.quota._daily_calls["q1"] = [time.time() - 100 for _ in range(4995)]
        result = await facade.quota.check_multi_dimension("q1", tokens=100, calls=5, concurrency=1)
        assert result["daily_calls"] is True
        assert result["overall"] is True
        result2 = await facade.quota.check_multi_dimension("q1", tokens=100, calls=10, concurrency=1)
        assert result2["daily_calls"] is False
        assert result2["overall"] is False

    @pytest.mark.asyncio
    async def test_concurrency_limit(self, facade: CoreFacade):
        facade.quota._current_concurrency["q2"] = 8
        r = await facade.quota.check_multi_dimension("q2", concurrency=3)
        assert r["concurrency"] is False
        facade.quota._current_concurrency["q2"] = 8
        r2 = await facade.quota.check_multi_dimension("q2", concurrency=2)
        assert r2["concurrency"] is True

    @pytest.mark.asyncio
    async def test_get_status(self, facade: CoreFacade):
        await facade.quota.consume("q3", 5000)
        status = await facade.quota.get_status("q3")
        assert status["tokens_used"] == 5000
        assert status["tokens_total"] == 100000
        assert status["tokens_remaining"] == 95000


class TestHumanReviewAutoAssign:
    @pytest.mark.asyncio
    async def test_l3_ticket_auto_assigned_reviewer(self, bundle: DynamicPortBundle):
        r = await bundle.intervention.evaluate({"query": "q", "result": "y" * 200}, level="l3")
        assert "l3_ticket_id" in r
        assert "l3_assigned_reviewer" in r
        assert r["l3_assigned_reviewer"] is not None

    @pytest.mark.asyncio
    async def test_round_robin_distribution(self):
        from agentportcore.engine.domain.dynamic.services.evaluation_framework import HumanReviewQueue

        q = HumanReviewQueue()
        q.set_reviewer_pool(["r1", "r2", "r3"])
        expected = ["r1", "r2", "r3", "r1", "r2", "r3"]
        for i in range(6):
            t = q.submit(f"run_{i}", "suite", "c", "d", {"k": "v"})
            reviewer = q.auto_assign_round_robin(t.ticket_id)
            assert reviewer == expected[i]


class TestSemanticDecomposeComplexityDriven:
    @pytest.mark.asyncio
    async def test_simple_intent_decomposes(self, bundle: DynamicPortBundle):
        subtasks = await bundle.semantic.decompose("你好")
        assert len(subtasks) >= 1
        assert "role" in subtasks[0]
        assert "description" in subtasks[0]

    @pytest.mark.asyncio
    async def test_complex_decomposes_multiple(self, bundle: DynamicPortBundle):
        subtasks = await bundle.semantic.decompose("全栈系统设计与实现")
        assert len(subtasks) >= 2
        for st in subtasks:
            assert "role" in st
            assert "description" in st


class TestCircuitBreaker:
    @pytest.mark.asyncio
    async def test_normal_operation_no_circuit(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import InterventionPortImpl

        port = InterventionPortImpl(auto_assign=False)
        r = await port.evaluate({"query": "q", "result": "y" * 200}, level="l2")
        assert r["status"] in ("pass", "fail")
        assert r["status"] != "circuit_open"

    @pytest.mark.asyncio
    async def test_circuit_opens_after_threshold(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import InterventionPortImpl

        port = InterventionPortImpl(auto_assign=False, eval_timeout=0.001)
        port._cb_failures["L2"] = 3
        port._cb_open_until["L2"] = 9999999999
        r = await port.evaluate({"query": "q", "result": "y"}, level="l2")
        assert r["status"] == "circuit_open"
        assert r.get("degraded_to") == "l1_rules"

    def test_half_open_allows_one_probe_then_rejects_second(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import InterventionPortImpl

        port = InterventionPortImpl(auto_assign=False)
        port._cb_open_until["L2"] = 0.001
        import time as _t

        _t.sleep(0.01)
        assert port._cb_state("L2") == "half_open"
        assert port._cb_allow("L2") is True
        assert port._cb_probes_open["L2"] is True
        assert port._cb_allow("L2") is False

    def test_three_failures_open_circuit(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import InterventionPortImpl

        port = InterventionPortImpl(auto_assign=False)
        assert port._cb_state("L2") == "closed"
        port._cb_record_failure("L2")
        port._cb_record_failure("L2")
        assert port._cb_state("L2") == "closed"
        port._cb_record_failure("L2")
        assert port._cb_state("L2") == "open"

    def test_half_open_probe_failure_reopens_circuit(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import InterventionPortImpl

        port = InterventionPortImpl(auto_assign=False)
        port._cb_open_until["L2"] = 0.001
        import time as _t

        _t.sleep(0.01)
        port._cb_allow("L2")
        port._cb_record_failure("L2")
        assert port._cb_state("L2") == "open"

    def test_half_open_probe_success_resets_to_closed(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import InterventionPortImpl

        port = InterventionPortImpl(auto_assign=False)
        port._cb_open_until["L2"] = 0.001
        import time as _t

        _t.sleep(0.01)
        port._cb_allow("L2")
        port._cb_reset("L2")
        assert port._cb_state("L2") == "closed"

    def test_get_circuit_state_returns_complete_snapshot(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import InterventionPortImpl

        port = InterventionPortImpl(auto_assign=False)
        port._cb_failures["L3"] = 1
        port._cb_open_until["L3"] = 9999999999
        state = port.get_circuit_state("L3")
        assert state["state"] == "open"
        assert state["consecutive_failures"] == 1
        assert state["probes_in_flight"] is False
        port._cb_open_until["L3"] = 0.001
        state2 = port.get_circuit_state("L3")
        assert state2["state"] == "half_open"
        port._cb_reset("L3")
        state3 = port.get_circuit_state("L3")
        assert state3["state"] == "closed"