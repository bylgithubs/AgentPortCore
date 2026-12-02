from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentportcore.engine.application.use_cases.agent_stream_service import (
    AgentEventType,
    AgentStreamService,
    agent_stream_service,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from agentportcore.engine.domain.entities.run import Run
    from agentportcore.engine.domain.entities.task_result import TaskResult


async def build_langchain_messages(run: Run) -> list:
    return await agent_stream_service.build_langchain_messages(run)


async def _iter_graph_events(
    graph: Any,
    messages: list,
    config: dict[str, Any],
    *,
    emit_chat_model_end: bool = True,
    emit_chain_end: bool = True,
    emit_tool_events: bool = True,
    emit_custom_events: bool = True,
) -> AsyncIterator[tuple[str | None, dict | None, str | None]]:
    async for item in AgentStreamService._iter_graph_events(
        graph,
        messages,
        config,
        emit_chat_model_end=emit_chat_model_end,
        emit_chain_end=emit_chain_end,
        emit_tool_events=emit_tool_events,
        emit_custom_events=emit_custom_events,
    ):
        yield item


async def consume_graph_stream(
    agent: Any,
    messages: list,
    run: Run,
    context_dict: dict,
) -> AsyncIterator[tuple[str, dict, str | None, str | None]]:
    async for event_type, payload, thread_id, output_snippet in agent_stream_service.consume_stream(
        agent, messages, run, context_dict
    ):
        yield event_type.value, payload, thread_id, output_snippet


async def stream_agent_with_cancel(
    run: Run,
    messages: list,
    ctx: Any,
    agent_context: dict,
) -> AsyncIterator[tuple[str, dict, str | None, str | None] | None]:
    async for evt in agent_stream_service.stream_agent_with_cancel(run, messages, ctx, agent_context):
        if evt is None:
            yield None
        else:
            event_type, payload, thread_id, output_snippet = evt
            yield event_type.value if isinstance(event_type, AgentEventType) else event_type, payload, thread_id, output_snippet


async def run_dag_node(
    *,
    run_id: str,
    node: Any,
    agent_context: dict,
    inputs: dict,
    thread_id: str,
    uid: str,
) -> TaskResult:
    return await agent_stream_service.run_dag_node(
        run_id=run_id,
        node=node,
        agent_context=agent_context,
        inputs=inputs,
        thread_id=thread_id,
        uid=uid,
    )
