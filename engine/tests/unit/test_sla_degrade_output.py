"""SLA degrade 降级产出 _produce_degraded_output 分支覆盖测试.

验证三条兜底链路:
  1. 已有成功节点结果 -> 复用合并 (不触发 L1 执行)
  2. 无成功结果 -> 切 L1 简化模板单节点执行
  3. 全链路异常 -> 降级提示文本 (确保用户拿到非空结果)
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentportcore.engine.application.use_cases import run_executor
from agentportcore.engine.domain.entities.task_result import TaskResult, TaskStatus


def _make_run() -> SimpleNamespace:
    return SimpleNamespace(conversation_thread_id="thread-x", uid="user-1")


@pytest.mark.asyncio
async def test_degrade_reuses_successful_node_results(monkeypatch):
    published: list[tuple[str, str, dict]] = []

    async def _fake_publish(run_id: str, event: str, payload: dict) -> None:
        published.append((run_id, event, payload))

    monkeypatch.setattr(run_executor.event_bus, "publish", _fake_publish)

    l1_called = {"flag": False}

    async def _fake_run_dag_node(**kwargs):
        l1_called["flag"] = True
        raise AssertionError("L1 fallback must not be called when successful results exist")

    monkeypatch.setattr(
        "agentportcore.engine.application.use_cases.agent_stream.run_dag_node",
        _fake_run_dag_node,
    )

    dag_results = {
        "n1": TaskResult(status=TaskStatus.SUCCESS, text="partial result A"),
        "n2": TaskResult(status=TaskStatus.ERROR, error="boom"),
        "n3": TaskResult(status=TaskStatus.SUCCESS, text="partial result B"),
    }

    out = await run_executor._produce_degraded_output(
        run=_make_run(),
        run_id="r1",
        user_query="hello world",
        dag_results=dag_results,
        primary_agent="ChatbotAgent",
        agent_context={},
    )

    assert "partial result A" in out
    assert "partial result B" in out
    assert "[error]" not in out
    assert "boom" not in out
    assert l1_called["flag"] is False
    assert any(e == "assistant_message" for _, e, _ in published)


@pytest.mark.asyncio
async def test_degrade_falls_back_to_l1_template(monkeypatch):
    monkeypatch.setattr(run_executor.event_bus, "publish", _noop_publish)

    async def _fake_run_dag_node(**kwargs):
        assert kwargs.get("node").node_id == "main"
        assert kwargs["agent_context"].get("complexity_level") == "L1"
        return TaskResult(status=TaskStatus.SUCCESS, text="L1 degraded answer")

    monkeypatch.setattr(
        "agentportcore.engine.application.use_cases.agent_stream.run_dag_node",
        _fake_run_dag_node,
    )

    dag_results = {
        "n1": TaskResult(status=TaskStatus.ERROR, error="failed"),
        "n2": TaskResult(status=TaskStatus.SKIPPED, text="skipped"),
    }

    out = await run_executor._produce_degraded_output(
        run=_make_run(),
        run_id="r2",
        user_query="need answer",
        dag_results=dag_results,
        primary_agent="ChatbotAgent",
        agent_context={},
    )

    assert out == "L1 degraded answer"


@pytest.mark.asyncio
async def test_degrade_all_failures_returns_nonempty_fallback(monkeypatch):
    monkeypatch.setattr(run_executor.event_bus, "publish", _noop_publish)

    async def _boom_run_dag_node(**kwargs):
        raise RuntimeError("L1 execution also failed")

    monkeypatch.setattr(
        "agentportcore.engine.application.use_cases.agent_stream.run_dag_node",
        _boom_run_dag_node,
    )

    out = await run_executor._produce_degraded_output(
        run=_make_run(),
        run_id="r3",
        user_query="q",
        dag_results=None,
        primary_agent="ChatbotAgent",
        agent_context={},
    )

    assert out.strip()
    assert "降级" in out
    assert "q" in out


async def _noop_publish(run_id: str, event: str, payload: dict) -> None:
    return None