"""动态域细粒度 Port use-case 级测试 — DCPAA Port 覆盖补齐后新增能力。

覆盖范围:
  PlanningPortImpl:  insert_step → reorder_steps → delete_step → replace_step 完整链路
  CollaborationPortImpl:  SharedContext 乐观锁 → version 校验失败 → 正常写入
  InterventionPortImpl:  rollback + trace 跨 Planning↔Intervention 共享验证
  DynamicPortBundle:  FederationRouter 单实例注入验证
"""

from __future__ import annotations

import pytest
from agentportcore.engine.domain.dynamic.services.port_group_impl import (
    CollaborationPortImpl,
    DynamicPortBundle,
    InterventionPortImpl,
    PlanningPortImpl,
    SemanticPortImpl,
    _DictKV,
)
from agentportcore.engine.domain.dynamic.services.federation_router import FederationRouter

# ═══════════════════════════════════════════════════════════
# PlanningPortImpl — PlanModifier + PlanState 完整链路
# ═══════════════════════════════════════════════════════════


class TestPlanningPortModifierChain:
    def test_insert_multiple_steps_then_reorder(self):
        port = PlanningPortImpl()
        plan_id = "plan-chain-1"
        s1 = port.insert_step(plan_id, {"name": "analyze"})
        s2 = port.insert_step(plan_id, {"name": "design"})
        s3 = port.insert_step(plan_id, {"name": "build"}, after_step_id=s1)
        assert s1 != s2 != s3

        port.reorder_steps(plan_id, new_order=[s1, s3, s2])
        store = port._plan_store.snapshot()
        steps = store[plan_id]["steps"]
        ids_in_order = [s["step_id"] for s in steps]
        assert ids_in_order == [s1, s3, s2]

    def test_delete_then_insert_after_orphan(self):
        port = PlanningPortImpl()
        plan_id = "plan-chain-2"
        s1 = port.insert_step(plan_id, {"name": "a"})
        s2 = port.insert_step(plan_id, {"name": "b"})
        port.delete_step(plan_id, s1)
        port.insert_step(plan_id, {"name": "c"}, after_step_id=s1)

        steps = port._plan_store.snapshot()[plan_id]["steps"]
        ids = [s["step_id"] for s in steps]
        assert s1 not in ids
        assert s2 in ids
        assert "c" in [s["name"] for s in steps]

    def test_replace_step_preserves_id(self):
        port = PlanningPortImpl()
        plan_id = "plan-chain-3"
        s1 = port.insert_step(plan_id, {"name": "old"})
        ok = port.replace_step(plan_id, s1, {"name": "new"})
        assert ok is True
        steps = port._plan_store.snapshot()[plan_id]["steps"]
        assert steps[0]["step_id"] == s1
        assert steps[0]["name"] == "new"

    def test_replace_nonexistent_step_returns_false(self):
        port = PlanningPortImpl()
        ok = port.replace_step("plan-empty", "ghost", {"name": "x"})
        assert ok is False

    def test_plan_state_lifecycle(self):
        port = PlanningPortImpl()
        plan_id = "plan-lifecycle"
        assert port.get_plan_state(plan_id) == "pending"

        port.set_plan_state(plan_id, "executing")
        assert port.get_plan_state(plan_id) == "executing"

        port.set_plan_state(plan_id, "interrupted")
        assert port.get_plan_state(plan_id) == "interrupted"

    def test_steps_survive_state_change(self):
        port = PlanningPortImpl()
        plan_id = "plan-steps-survive"
        sid = port.insert_step(plan_id, {"name": "step-a"})
        port.set_plan_state(plan_id, "executing")
        port.insert_step(plan_id, {"name": "step-b"}, after_step_id=sid)

        store = port._plan_store.snapshot()
        steps = store[plan_id]["steps"]
        assert len(steps) == 2


# ═══════════════════════════════════════════════════════════
# PlanningPortImpl — 可插拔存储后端
# ═══════════════════════════════════════════════════════════


class TestPlanningPortPluggableStore:
    def test_plan_store_backend_injected(self):
        custom_store = _DictKV()
        custom_state = _DictKV()
        port = PlanningPortImpl(plan_store_backend=custom_store, state_store_backend=custom_state)

        port.insert_step("p1", {"name": "x"})
        port.set_plan_state("p1", "executing")

        assert custom_store.get("p1") is not None
        assert custom_state.get("p1") == "executing"

    def test_default_backend_is_dictkv(self):
        port = PlanningPortImpl()
        assert isinstance(port._plan_store, _DictKV)
        assert isinstance(port._state_store, _DictKV)


# ═══════════════════════════════════════════════════════════
# CollaborationPortImpl — SharedContext 乐观锁 + 跨 Run
# ═══════════════════════════════════════════════════════════


class TestCollaborationPortSharedContext:
    def test_write_read_roundtrip(self):
        port = CollaborationPortImpl()
        ok = port.write_shared_context("run-1", "topic", "AI", "agent_a")
        assert ok is True
        v = port.get_shared_context("run-1", "topic")
        assert v == "AI"

    def test_write_with_version_conflict_fails(self):
        port = CollaborationPortImpl()
        port.write_shared_context("run-2", "counter", 1, "agent_a")
        port.write_shared_context("run-2", "counter", 5, "agent_b")
        bad = port.write_shared_context("run-2", "counter", 99, "agent_a", expected_version=0)
        assert bad is False

    def test_version_after_conflict_is_correct(self):
        port = CollaborationPortImpl()
        port.write_shared_context("run-3", "v", "first", "x")
        port.write_shared_context("run-3", "v", "second", "y")
        bad = port.write_shared_context("run-3", "v", "bad", "z", expected_version=1)
        assert bad is False
        ok = port.write_shared_context("run-3", "v", "third", "z", expected_version=2)
        assert ok is True
        assert port.get_shared_context("run-3", "v") == "third"

    def test_read_all_entries(self):
        port = CollaborationPortImpl()
        port.write_shared_context("run-4", "k1", 1, "a")
        port.write_shared_context("run-4", "k2", 2, "b")
        all_vals = port.get_shared_context("run-4")
        assert isinstance(all_vals, dict)
        assert all_vals.get("k1") == 1
        assert all_vals.get("k2") == 2


# ═══════════════════════════════════════════════════════════
# InterventionPortImpl — rollback + trace 共享验证
# ═══════════════════════════════════════════════════════════


class TestInterventionPortTraceAndRollback:
    def test_rollback_returns_false_when_no_trace(self):
        interv = InterventionPortImpl()
        ok = interv.rollback("ghost-plan", "cp1")
        assert ok is False

    def test_get_trace_empty_when_no_session(self):
        interv = InterventionPortImpl()
        t = interv.get_execution_trace("sess-none")
        assert t == {}

    def test_rollback_clears_matching_traces(self):
        plan_id = "plan-rb-1"
        bundle = DynamicPortBundle()
        shared_traces = bundle.planning._traces
        shared_traces[f"{plan_id}-sess-a"] = {"wave": 1}
        shared_traces[f"{plan_id}-sess-b"] = {"wave": 2}
        shared_traces["unrelated"] = {"wave": 99}

        ok = bundle.intervention.rollback(plan_id, "cp-before")
        assert ok is True
        assert plan_id not in " ".join(shared_traces.keys())
        assert shared_traces["unrelated"] == {"wave": 99}


# ═══════════════════════════════════════════════════════════
# DynamicPortBundle — FederationRouter 单实例注入验证
# ═══════════════════════════════════════════════════════════


class TestDynamicPortBundleDi:
    def test_single_federation_router_shared(self):
        bundle = DynamicPortBundle()
        assert bundle._federation_router is bundle.collaboration._router
        assert bundle._federation_router is bundle.semantic._federation

    def test_bundle_trace_shared_between_planning_and_intervention(self):
        bundle = DynamicPortBundle()
        assert bundle.planning._traces is bundle.intervention._traces

    def test_custom_federation_router_preserved(self):
        custom = FederationRouter()
        bundle = DynamicPortBundle(federation_router=custom)
        assert bundle._federation_router is custom
        assert bundle.collaboration._router is custom
        assert bundle.semantic._federation is custom


# ═══════════════════════════════════════════════════════════
# PlanningPortImpl / SemanticPortImpl — 独立实例各自有 store
# ═══════════════════════════════════════════════════════════


class TestPlanningPortIndependence:
    def test_two_ports_have_separate_stores(self):
        p1 = PlanningPortImpl()
        p2 = PlanningPortImpl()
        p1.insert_step("shared-id", {"name": "a"})
        assert p2._plan_store.get("shared-id") is None


# ═══════════════════════════════════════════════════════════
# LangGraphSaverKV — 接口 mock 验证 (不需要真实 Postgres)
# ═══════════════════════════════════════════════════════════


class _MockCheckpointTuple:
    def __init__(self, checkpoint, metadata=None):
        self.checkpoint = checkpoint
        self.metadata = metadata or {}


class _MockSaver:
    def __init__(self):
        self._store = {}

    def put(self, config, checkpoint, metadata, new_versions):
        tid = config["configurable"]["thread_id"]
        self._store[tid] = (checkpoint, metadata)

    def get_tuple(self, config):
        tid = config["configurable"]["thread_id"]
        entry = self._store.get(tid)
        if entry is None:
            return None
        ckpt, metadata = entry
        return _MockCheckpointTuple(ckpt, metadata)

    def delete_thread(self, tid):
        self._store.pop(tid, None)


class TestLangGraphSaverKVAdapter:
    def test_set_get_roundtrip_with_mock_saver(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import LangGraphSaverKV

        kv = LangGraphSaverKV(_MockSaver())
        kv.set("p1", {"name": "plan-a"})
        assert kv.get("p1") == {"name": "plan-a"}

    def test_delete(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import LangGraphSaverKV

        kv = LangGraphSaverKV(_MockSaver())
        kv.set("p2", "val")
        kv.delete("p2")
        assert kv.get("p2") is None

    def test_nonexistent_get_returns_none(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import LangGraphSaverKV

        kv = LangGraphSaverKV(_MockSaver())
        assert kv.get("ghost") is None

    def test_planning_port_with_custom_kv_backend(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import PlanningPortImpl, _DictKV

        plan_store = _DictKV()
        state_store = _DictKV()
        port = PlanningPortImpl(plan_store_backend=plan_store, state_store_backend=state_store)
        sid = port.insert_step("plan-custom", {"name": "step"})
        port.set_plan_state("plan-custom", "executing")
        assert port.get_plan_state("plan-custom") == "executing"
        store_snapshot = plan_store.snapshot()
        assert "plan-custom" in store_snapshot
        assert any(s["step_id"] == sid for s in store_snapshot["plan-custom"]["steps"])

    def test_langgraph_memory_saver_kv_roundtrip(self):
        """用真实 MemorySaver 验证 LangGraphSaverKV metadata 桥接方案。"""
        from agentportcore.engine.domain.dynamic.services.port_group_impl import LangGraphSaverKV
        from langgraph.checkpoint.memory import MemorySaver

        saver = MemorySaver()
        kv = LangGraphSaverKV(saver, thread_id_prefix="kv-")

        kv.set("a", {"name": "alpha", "steps": [1, 2, 3]})
        kv.set("b", "plain-string")
        kv.set("c", 42)

        assert kv.get("a") == {"name": "alpha", "steps": [1, 2, 3]}
        assert kv.get("b") == "plain-string"
        assert kv.get("c") == 42
        assert kv.get("ghost") is None

        kv.set("a", {"name": "alpha-v2"})
        assert kv.get("a") == {"name": "alpha-v2"}

        kv.delete("b")
        assert kv.get("b") is None

    def test_langgraph_saver_interface_compatibility(self):
        """验证 LangGraph PostgresSaver / AsyncPostgresSaver 接口签名与适配器兼容。"""
        import inspect

        from langgraph.checkpoint.base import BaseCheckpointSaver

        saver_classes = []
        try:
            from langgraph.checkpoint.postgres import PostgresSaver

            saver_classes.append(PostgresSaver)
        except ImportError:
            pass
        try:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            saver_classes.append(AsyncPostgresSaver)
        except ImportError:
            pass
        saver_classes.append(BaseCheckpointSaver)

        for cls in saver_classes:
            assert hasattr(cls, "put"), f"{cls.__name__} missing put"
            assert hasattr(cls, "get_tuple"), f"{cls.__name__} missing get_tuple"
            put_sig = inspect.signature(cls.put)
            params = list(put_sig.parameters.keys())
            assert params[:4] == ["self", "config", "checkpoint", "metadata"], (
                f"{cls.__name__}.put signature mismatch: {params[:4]}"
            )
        assert len(saver_classes) >= 3, (
            f"expected PostgresSaver + AsyncPostgresSaver + BaseCheckpointSaver, got {[c.__name__ for c in saver_classes]}"
        )


class TestPlanEntitySync:
    """PlanEntity ↔ LangGraph StateGraph 双向同步验证。"""

    def test_build_plan_entity_from_dag_plan(self):
        """DagPlan dataclass → PlanEntity Pydantic v2 完整转换。"""
        from agentportcore.engine.domain.dynamic.services.port_group_impl import PlanningPortImpl
        from agentportcore.engine.domain.entities.dag import DagNode, DagPlan

        dag = DagPlan(
            nodes=[
                DagNode(node_id="n1", agent_slug="a1", description="step X"),
                DagNode(node_id="n2", agent_slug="a2", description="step Y", depends_on=["n1"]),
                DagNode(node_id="n3", agent_slug="a3", description="verify"),
            ],
            waves=[["n1"], ["n2"], ["n3"]],
            verify_node=DagNode(node_id="n3", agent_slug="a3", description="s3"),
            plan_type="langgraph_wave_parallel",
            complexity_level="L2",
        )

        impl = PlanningPortImpl()
        entity = impl._build_plan_entity_from_dag("plan-1", dag)

        assert entity.plan_id == "plan-1"
        assert entity.step_count == 3
        assert entity.waves == [["n1"], ["n2"], ["n3"]]
        assert entity.verify_step_id == "n3"
        assert entity.plan_type == "langgraph_wave_parallel"
        assert entity.complexity_level == "L2"
        assert entity.get_step("n1").agent == "a1"
        assert entity.get_step("n1").wave == 0
        assert entity.get_step("n2").wave == 1
        assert entity.get_step("n3").wave == 2

    def test_sync_from_execution_updates_step_status(self):
        """step_results → PlanStep.status/result/error 正确映射。"""
        from agentportcore.engine.domain.dynamic.services.port_group_impl import PlanningPortImpl
        from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
        from agentportcore.engine.domain.entities.plan import PlanStatus, StepStatus

        dag = DagPlan(
            nodes=[
                DagNode(node_id="n1", agent_slug="a1", description="s1"),
                DagNode(node_id="n2", agent_slug="a2", description="s2"),
                DagNode(node_id="n3", agent_slug="a3", description="s3"),
            ],
            waves=[["n1"], ["n2", "n3"]],
        )

        impl = PlanningPortImpl()
        step_results = {
            "n1": {"status": "completed", "output": "ok"},
            "n2": {"status": "completed", "output": "done"},
            "n3": {"status": "failed", "error": "timeout"},
        }

        entity = impl._sync_from_execution("plan-2", dag, step_results, ["n3"])

        assert entity.status == PlanStatus.FAILED
        assert entity.get_step("n1").status == StepStatus.COMPLETED
        assert entity.get_step("n2").status == StepStatus.COMPLETED
        assert entity.get_step("n3").status == StepStatus.FAILED
        assert entity.get_step("n3").error == "timeout"

        stored = impl._load_plan("plan-2")
        assert stored.step_count == 3
        assert stored.status == PlanStatus.FAILED

    def test_sync_all_completed_sets_entity_completed(self):
        """全部 step 完成 → PlanEntity.COMPLETED。"""
        from agentportcore.engine.domain.dynamic.services.port_group_impl import PlanningPortImpl
        from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
        from agentportcore.engine.domain.entities.plan import PlanStatus

        dag = DagPlan(
            nodes=[
                DagNode(node_id="n1", agent_slug="a1", description="s1"),
                DagNode(node_id="n2", agent_slug="a2", description="s2"),
            ],
            waves=[["n1"], ["n2"]],
        )
        impl = PlanningPortImpl()
        step_results = {
            "n1": {"status": "completed"},
            "n2": {"status": "completed"},
        }
        entity = impl._sync_from_execution("plan-3", dag, step_results, [])
        assert entity.status == PlanStatus.COMPLETED
        assert impl.get_plan_state("plan-3") == "completed"
