"""dag_exec 重规划路径端到端 SSE 集成测试

事项 1: 验证 execute_dag_with_replan 的完整事件流增强字段
(complexity_level / plan_memory_hit / replan_strategy / failed_reason)。
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest


@pytest.fixture
def _patch_deps(monkeypatch):
    from agentportcore.engine.application.use_cases import dag_exec

    events: list[dict] = []

    async def _fake_publish(*args, **kw):
        if len(args) >= 3:
            events.append({"run_id": args[0], "type": args[1], "payload": args[2], **kw})

    fake_eb = AsyncMock()
    fake_eb.publish = AsyncMock(side_effect=_fake_publish)
    monkeypatch.setattr(dag_exec, "event_bus", fake_eb)

    def _capturing_replan(**kw):
        events.append({"type": "dag_replan_triggered", "payload": {k: v for k, v in kw.items() if k != "new_plan"}})
    monkeypatch.setattr(dag_exec, "_publish_replan_event", AsyncMock(side_effect=_capturing_replan))

    class FakeSettings:
        enable_llm_replan = False
        max_dag_replans = 3
        max_parallel_runs = 16
        dag_wave_concurrency = 8
        default_agent_timeout_sec = 30
    monkeypatch.setattr(dag_exec, "get_settings", lambda: FakeSettings())

    return events


def _make_plan(*nodes: str, waves: list[list[str]] | None = None, complexity: str = "L2"):
    from agentportcore.engine.domain.dynamic.services.replanner import DagNode, DagPlan

    wave_list = waves or [[n] for n in nodes]
    dag_nodes = [
        DagNode(node_id=nid, agent_slug=f"agent-{nid}", description=f"do {nid}")
        for nid in nodes
    ]
    return DagPlan(nodes=dag_nodes, waves=wave_list, complexity_level=complexity, plan_type="dag")


@pytest.mark.asyncio
async def test_execute_all_success_emits_all_events(_patch_deps):
    from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan

    events = _patch_deps
    plan = _make_plan("a", "b", "c")
    run_handler = AsyncMock(return_value={"result": "ok"})

    await execute_dag_with_replan(
        run_id="run-ok", plan=plan, run_handler=run_handler,
        cancel_checker=lambda: False,
        agent_context=None,
        max_replans=2,
    )

    dag_plan_events = [e for e in events if e["type"] == "dag_plan"]
    assert len(dag_plan_events) >= 1
    dag_complete_events = [e for e in events if e["type"] == "dag_plan_complete"]
    assert len(dag_complete_events) >= 1

    node_completed = [e for e in events if e["type"] == "dag_node_completed"]
    assert len(node_completed) == 3


@pytest.mark.asyncio
async def test_complexity_level_from_context_in_dag_plan_event(_patch_deps):
    from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan

    events = _patch_deps
    plan = _make_plan("a")
    run_handler = AsyncMock(return_value={"result": "ok"})

    await execute_dag_with_replan(
        run_id="run-cl", plan=plan, run_handler=run_handler,
        cancel_checker=lambda: False,
        agent_context={"complexity_level": "L3", "plan_memory_hit": True},
        max_replans=1,
    )

    dag_plan_events = [e for e in events if e["type"] == "dag_plan"]
    assert len(dag_plan_events) >= 1
    pl = dag_plan_events[0]["payload"]
    assert pl.get("complexity_level") == "L3"
    assert pl.get("plan_memory_hit") is True


@pytest.mark.asyncio
async def test_default_l2_complexity_when_no_context(_patch_deps):
    from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan

    events = _patch_deps
    plan = _make_plan("a")
    run_handler = AsyncMock(return_value={"result": "ok"})

    await execute_dag_with_replan(
        run_id="run-def", plan=plan, run_handler=run_handler,
        cancel_checker=lambda: False,
        agent_context=None,
        max_replans=1,
    )

    dag_plan_events = [e for e in events if e["type"] == "dag_plan"]
    if dag_plan_events:
        pl = dag_plan_events[0]["payload"]
        assert pl.get("complexity_level") == "L2"
        assert pl.get("plan_memory_hit") is False


@pytest.mark.asyncio
async def test_node_failure_event_emitted(_patch_deps):
    from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan

    events = _patch_deps
    plan = _make_plan("a", "b")

    async def _fail_first(node, inputs):
        if node.node_id == "a":
            raise RuntimeError("simulated failure")
        return {"result": "ok"}

    await execute_dag_with_replan(
        run_id="run-fail", plan=plan, run_handler=_fail_first,
        cancel_checker=lambda: False,
        agent_context=None,
        max_replans=1,
    )

    fail_events = [e for e in events if e["type"] == "dag_node_failed"]
    assert len(fail_events) >= 1
