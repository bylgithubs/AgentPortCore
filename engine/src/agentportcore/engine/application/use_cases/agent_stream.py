from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING, Any

from agentportcore.engine.application.deps import (
    dag_state_repository,
    event_bus,
    step_span_bridge,
    step_tracer,
)
from agentportcore.engine.application.use_cases.hitl_service import ApprovalStatus, hitl_service
from agentportcore.engine.domain.stable import get_core_facade
from agentportcore.engine.domain.value_objects.step import StepType
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
from langchain_core.messages import AIMessage, HumanMessage

from .run_support import get_checkpointer, get_store, load_messages, persist_assistant_message

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from agentportcore.engine.domain.entities.run import Run


async def build_langchain_messages(run: Run) -> list:
    from agentportcore.engine.domain.entities.message import message_content_to_langchain

    messages: list = []
    thread_id = str(run.conversation_thread_id) if run.conversation_thread_id else None
    history = await load_messages(thread_id) if thread_id else []
    for msg in history:
        role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", None)
        raw_content = msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", "")
        content_blocks = msg.get("content_blocks") if isinstance(msg, dict) else getattr(msg, "content_blocks", None)
        if role == "user":
            messages.append(HumanMessage(content=message_content_to_langchain(raw_content, content_blocks)))
        elif role == "assistant":
            messages.append(AIMessage(content=raw_content))

    input_data = run.input_payload or {}
    new_user_msg = input_data.get("message") if isinstance(input_data, dict) else None
    new_user_blocks = input_data.get("content_blocks") if isinstance(input_data, dict) else None
    if new_user_msg is not None or new_user_blocks:
        messages.append(HumanMessage(content=message_content_to_langchain(new_user_msg or "", new_user_blocks)))

    return messages


def _json_safe(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(i) for i in obj]
    if hasattr(obj, "content"):
        content = getattr(obj, "content", None)
        if isinstance(content, str):
            return content
    if hasattr(obj, "model_dump"):
        try:
            return _json_safe(obj.model_dump())
        except Exception:
            pass
    if hasattr(obj, "dict"):
        try:
            return _json_safe(obj.dict())
        except Exception:
            pass
    return str(obj)[:2000]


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
    """统一的 LangChain astream_events 迭代器。

    抽取原因：consume_graph_stream 和 run_dag_node 内部的事件解析逻辑高度重复，
    统一在此处理空 chunk 过滤、thread_id 传播、输出归一化。

    Yields (event_type, data_dict, thread_id)
    - event_type: chat_model_stream | tool_start | tool_end | custom | chat_model_end | None(结束)
    """
    last_thread_id: str | None = None
    full_content = ""

    async for event in graph.astream_events(
        {"messages": messages},
        config=config,
        version="v2",
    ):
        method = event.get("event")
        event_name = event.get("name", "")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}

        thread_id = last_thread_id
        if metadata:
            tid = metadata.get("thread_id")
            if tid:
                thread_id = tid
        last_thread_id = thread_id

        if method == "on_chat_model_stream":
            chunk = data.get("chunk") if isinstance(data, dict) else None
            if chunk and hasattr(chunk, "content"):
                _c = chunk.content
                if _c and _c.strip():
                    yield "chat_model_stream", {"content": _c}, thread_id

        elif emit_tool_events and method == "on_tool_start":
            yield "tool_start", {"tool_name": event_name, "args": data.get("args", {})}, thread_id

        elif emit_tool_events and method == "on_tool_end":
            raw_out = data.get("output")
            tool_out = str(raw_out)[:500] if not isinstance(raw_out, (str, int, float, bool, list, dict, type(None))) else raw_out
            yield "tool_end", {"tool_name": event_name, "output": tool_out}, thread_id

        elif emit_custom_events and method == "on_custom_event":
            yield "custom", _json_safe(data), thread_id

        elif method == "on_chat_model_end":
            output = data.get("output") if isinstance(data, dict) else None
            if isinstance(output, AIMessage) and output.content:
                full_content = output.content

        elif emit_chain_end and method == "on_chain_end" and event_name == "LangGraph":
            output = data.get("output") if isinstance(data, dict) else None
            if isinstance(output, dict):
                msgs = output.get("messages", [])
                if msgs:
                    last_msg = msgs[-1]
                    if isinstance(last_msg, AIMessage) and last_msg.content:
                        full_content = last_msg.content
                    elif not full_content and isinstance(last_msg, AIMessage):
                        full_content = str(last_msg.content) if last_msg.content else ""
            if full_content:
                yield "chat_model_end", {"message": full_content, "content": full_content}, thread_id

    yield None, {"full_content": full_content}, None


async def consume_graph_stream(
    agent: Any,
    messages: list,
    run: Run,
    context_dict: dict,
) -> AsyncIterator[tuple[str, dict, str | None, str | None]]:
    graph = await agent.get_graph(context=context_dict)

    checkpointer = await get_checkpointer()
    store = await get_store()

    config: dict[str, Any] = {
        "configurable": {
            "thread_id": str(run.conversation_thread_id) if run.conversation_thread_id else None,
            "run_id": str(run.id),
            "uid": run.uid,
        },
        "recursion_limit": 50,
    }
    if checkpointer is not None:
        config["checkpointer"] = checkpointer
    if store is not None:
        config["store"] = store

    full_content = ""
    conv_thread = str(run.conversation_thread_id) if run.conversation_thread_id else ""

    async for event_type, data, thread_id in _iter_graph_events(graph, messages, config):
        if event_type is None:
            full_content = (data or {}).get("full_content", full_content)
            continue
        if event_type == "chat_model_stream":
            yield "loading", {"content": data["content"]}, thread_id, None
        elif event_type == "tool_start":
            yield "tool_start", data, thread_id, None
        elif event_type == "tool_end":
            yield "tool_end", data, thread_id, None
        elif event_type == "custom":
            yield "custom", data, thread_id, None
        elif event_type == "chat_model_end":
            full_content = data["content"]
            await persist_assistant_message(conv_thread, run.uid, data["content"])
            yield "assistant_message", {"content": data["content"]}, thread_id, data["content"]

    yield None, {}, None, full_content


async def stream_agent_with_cancel(
    run: Run,
    messages: list,
    ctx: Any,
    agent_context: dict,
) -> AsyncIterator[tuple[str, dict, str | None, str | None] | None]:
    from agentportcore.engine.agents.chatbot.graph import ChatbotAgent

    agent = ChatbotAgent()

    cancel_task = safe_create_task(ctx.wait_cancelled(), name='agent_stream_cancel')

    try:
        last_output = ""
        assistant_emitted = False
        active_spans: dict[str, Any] = {}
        async for event in consume_graph_stream(agent, messages, run, agent_context):
            if event is None:
                continue
            if ctx.is_cancelled():
                for span in active_spans.values():
                    with contextlib.suppress(Exception):
                        span.end()
                return
            event_type, payload, thread_id, output_snippet = event
            if event_type is None:
                if output_snippet:
                    last_output = output_snippet
                continue
            if output_snippet:
                last_output = output_snippet
            if event_type == "assistant_message":
                if assistant_emitted:
                    continue
                assistant_emitted = True
            if event_type == "tool_start":
                tool_name = payload.get("tool_name", "")
                tool_args = payload.get("args", {})
                assessment = get_core_facade().tool_risk.assess_tool(tool_name, tool_args)

                step_id, span = await step_span_bridge.attach_step_to_span(
                    run_id=str(run.id),
                    step_type=StepType.TOOL_START,
                    agent_id=run.agent_slug,
                    input_data={"tool_name": tool_name, "args": tool_args, "risk": assessment.risk_level.name},
                )
                if span is not None:
                    active_spans[step_id] = span
                else:
                    step_id = await step_tracer.create_step(
                        str(run.id),
                        StepType.TOOL_START,
                        agent_id=run.agent_slug,
                        input_data={"tool_name": tool_name, "args": tool_args, "risk": assessment.risk_level.name},
                    )

                if assessment.requires_approval:
                    apr = hitl_service.create_request(
                        run_id=str(run.id),
                        step_id=step_id,
                        tool_name=tool_name,
                        tool_args=tool_args,
                        risk_level=assessment.risk_level.name,
                        reason=assessment.reason,
                    )
                    await event_bus.publish(
                        str(run.id),
                        "approval_required",
                        {
                            "tool": tool_name,
                            "risk": assessment.risk_level.name,
                            "step_id": step_id,
                            "request_id": apr.request_id,
                        },
                    )

                    result = await hitl_service.wait_for_approval(apr.request_id)
                    if result.status == ApprovalStatus.APPROVED:
                        await event_bus.publish(
                            str(run.id),
                            "approval_resumed",
                            {"request_id": apr.request_id, "tool": tool_name},
                        )
                    elif result.status == ApprovalStatus.REJECTED:
                        await step_tracer.complete_step(
                            step_id, output_data={"result": "rejected", "comment": result.approver_comment}
                        )
                        step_span_bridge.end_step_span(step_id, success=False, output_data={"result": "rejected"})
                        active_spans.pop(step_id, None)
                        await event_bus.publish(
                            str(run.id),
                            "approval_rejected",
                            {"request_id": apr.request_id, "tool": tool_name},
                        )
                        return
                    elif result.status == ApprovalStatus.TIMEOUT:
                        await step_tracer.complete_step(step_id, output_data={"result": "timeout"})
                        step_span_bridge.end_step_span(step_id, success=False, output_data={"result": "timeout"})
                        active_spans.pop(step_id, None)
                        return
                    elif result.status == ApprovalStatus.CANCELLED:
                        await step_tracer.complete_step(step_id, output_data={"result": "cancelled"})
                        step_span_bridge.end_step_span(step_id, success=False, output_data={"result": "cancelled"})
                        active_spans.pop(step_id, None)
                        return

            if event_type == "tool_end":
                tool_name = payload.get("tool_name", "")
                output_preview = str(payload.get("output", ""))[:500]

                span_step_id = None
                for sid, span in list(active_spans.items()):
                    span_attrs = getattr(span, "attributes", {}) if span else {}
                    if span_attrs.get("agentportcore.step_type") == StepType.TOOL_START.value:
                        span_step_id = sid
                        break

                if span_step_id:
                    await step_tracer.complete_step(span_step_id, output_data={"preview": output_preview})
                    step_span_bridge.end_step_span(
                        span_step_id,
                        success=True,
                        output_data={"preview": output_preview, "tool_name": tool_name},
                    )
                    active_spans.pop(span_step_id, None)
                else:
                    step_id = await step_tracer.create_step(
                        str(run.id),
                        StepType.TOOL_END,
                        agent_id=run.agent_slug,
                        input_data={"tool_name": tool_name},
                    )
                    await step_tracer.complete_step(step_id, output_data={"preview": output_preview})

            yield event_type, payload, thread_id, output_snippet
            yield None
        if last_output and not assistant_emitted:
            yield "assistant_message", {"content": last_output}, None, last_output
    finally:
        cancel_task.cancel()
        for sid, span in list(active_spans.items()):
            step_span_bridge.end_step_span(sid, success=False, output_data={"result": "finally_cleanup"})
        active_spans.clear()
        with contextlib.suppress(asyncio.CancelledError):
            await cancel_task


async def run_dag_node(
    *,
    run_id: str,
    node: Any,
    agent_context: dict,
    inputs: dict,
    thread_id: str,
    uid: str,
) -> str:
    from agentportcore.engine.agents.chatbot.graph import ChatbotAgent

    agent = ChatbotAgent()
    graph = await agent.get_graph(context=agent_context)
    checkpointer = await get_checkpointer()
    store = await get_store()
    dag_config: dict[str, Any] = {
        "configurable": {
            "thread_id": thread_id,
            "uid": uid,
            "run_id": run_id,
        },
        "recursion_limit": 50,
    }
    if checkpointer is not None:
        dag_config["checkpointer"] = checkpointer
    if store is not None:
        dag_config["store"] = store

    node_input = HumanMessage(
        content=f"任务: {node.description}\n上下文: {json.dumps({k: str(v)[:500] for k, v in inputs.items()}, ensure_ascii=False)}"
    )

    full_content = ""
    _pending_batch = ""

    async def _flush_batch():
        nonlocal _pending_batch
        if _pending_batch:
            await event_bus.publish(run_id, "loading", {"content": _pending_batch}, thread_id=thread_id)
            _pending_batch = ""

    async for event_type, data, _ in _iter_graph_events(graph, [node_input], dag_config):
        if event_type is None:
            full_content = (data or {}).get("full_content", full_content)
            break

        if event_type == "chat_model_stream":
            full_content += data["content"]
            _pending_batch += data["content"]
        elif event_type == "tool_start":
            await _flush_batch()
            await event_bus.publish(run_id, "tool_start", data, thread_id=thread_id)
        elif event_type == "tool_end":
            await _flush_batch()
            await event_bus.publish(
                run_id,
                "tool_end",
                {**data, "output": str(data.get("output", ""))[:500]},
                thread_id=thread_id,
            )
        elif event_type == "chat_model_end":
            await _flush_batch()
            full_content = data["content"]

    await _flush_batch()
    await event_bus.publish(run_id, "dag_node_done", {"node_id": node.node_id, "output_preview": full_content[:300]})
    await dag_state_repository.persist_node_state(run_id, node.node_id, "completed", output_preview=full_content[:500])
    return full_content
