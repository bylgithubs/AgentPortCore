from __future__ import annotations

import asyncio
import contextlib
import json
from contextvars import ContextVar
from enum import Enum
from typing import TYPE_CHECKING, Any

from agentportcore.engine.application.deps import (
    dag_state_repository,
    event_bus,
    step_span_bridge,
    step_tracer,
)
from agentportcore.engine.application.use_cases.hitl_service import ApprovalStatus, hitl_service
from agentportcore.engine.application.use_cases.run_support import (
    get_checkpointer,
    get_store,
    load_messages,
)
from agentportcore.engine.domain.stable import get_core_facade
from agentportcore.engine.domain.value_objects.step import StepType
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
from langchain_core.messages import AIMessage, HumanMessage
from loguru import logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from agentportcore.engine.domain.entities.task_result import TaskResult


class AgentEventType(str, Enum):
    LOADING = "loading"
    TOOL_START = "tool_start"
    TOOL_END = "tool_end"
    CUSTOM = "custom"
    ASSISTANT_MESSAGE = "assistant_message"
    DAG_NODE_DONE = "dag_node_done"
    REASONING_STREAM = "reasoning_stream"


_run_token_usage_acc: ContextVar[dict | None] = ContextVar("run_token_usage_acc", default=None)


def start_token_usage_accumulation() -> tuple[Any, dict]:
    acc = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "calls": 0}
    token = _run_token_usage_acc.set(acc)
    return token, acc


def reset_token_usage_accumulation(token: Any) -> None:
    with contextlib.suppress(Exception):
        _run_token_usage_acc.reset(token)


def snapshot_token_usage(acc: dict | None) -> dict | None:
    if not acc or not acc.get("calls"):
        return None
    return {
        "input_tokens": acc["input_tokens"],
        "output_tokens": acc["output_tokens"],
        "total_tokens": acc["total_tokens"],
        "calls": acc["calls"],
    }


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


class AgentStreamService:
    """统一的 Agent 流式输出服务。

    封装 LangGraph astream_events 的事件解析、checkpointer 配置、
    HITL 审批、step tracer 绑定、DAG 节点执行流式等能力。
    所有事件输出都经过 _iter_graph_events 标准化，
    上层消费方只需要处理 AgentEventType 枚举定义的语义事件。

    用法:
        svc = AgentStreamService()
        async for evt in svc.consume_stream(agent, messages, run, context_dict):
            if evt.event_type == AgentEventType.LOADING:
                ...
    """

    @staticmethod
    def _extract_content_text(content: Any) -> str:
        """安全地从 AIMessage/AIMessageChunk.content 提取纯文本。

        content 可能是 str / list[dict] / list[str] / None。
        LangChain 的 AIMessage.content 在多模态场景下是 list[dict] (content blocks)，
        普通文本场景下是 str。
        """
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "text":
                        parts.append(block.get("text", ""))
                    elif "text" in block:
                        parts.append(str(block["text"]))
                elif isinstance(block, str):
                    parts.append(block)
            return "".join(parts)
        if content is None:
            return ""
        return str(content)

    @staticmethod
    def _extract_reasoning(chunk: Any) -> str:
        """从 AIMessageChunk 中提取模型推理/思考文本（reasoning）。

        主流推理模型（DeepSeek-R / OpenAI o 系列 / 通义千问 QwQ 等）会把
        思考过程放在 ``additional_kwargs["reasoning_content"]``，部分提供方放在
        ``response_metadata``。这里统一兜底提取，供前端实时展示思考过程。
        """
        if chunk is None:
            return ""
        ak = getattr(chunk, "additional_kwargs", None) or {}
        for key in ("reasoning_content", "reasoning", "thinking"):
            val = ak.get(key)
            if isinstance(val, str) and val.strip():
                return val
        rm = getattr(chunk, "response_metadata", None) or {}
        for key in ("reasoning_content", "reasoning"):
            val = rm.get(key)
            if isinstance(val, str) and val.strip():
                return val
        return ""

    async def build_langchain_messages(self, run: Any) -> list:
        from agentportcore.engine.domain.entities.message import message_content_to_langchain

        messages: list = []
        thread_id = str(run.conversation_thread_id) if run.conversation_thread_id else None
        history = await load_messages(thread_id) if thread_id else []

        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        max_messages = settings.memory_session_recent_window

        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore
        from agentportcore.engine.agents.memory.session_memory import SessionMemoryService
        from langchain_core.messages import SystemMessage

        uid = getattr(run, "uid", "default")
        if thread_id and settings.cognitive_memory_enabled:
            session_summary = await SessionMemoryService(uid).get_session_summary(thread_id)
            if session_summary:
                messages.append(SystemMessage(content=f"[Session Summary]\n{session_summary}"))

            core_memories = await SemanticMemoryStore(uid=uid).get_core_memory()
            if core_memories:
                core_block = "\n".join(f"- {e.content}" for e in core_memories)
                messages.append(SystemMessage(content=f"[Core Memory]\n{core_block}"))

        input_data = run.input_payload or {}
        working_memory_ctx = None
        if isinstance(input_data, dict):
            agent_ctx = input_data.get("agent_context", {})
            if isinstance(agent_ctx, dict):
                working_memory_ctx = agent_ctx.get("working_memory")
        if working_memory_ctx:
            messages.append(SystemMessage(content=f"[Working Memory]\n{working_memory_ctx}"))

        recent_history = history[-max_messages:] if len(history) > max_messages else history
        from agentportcore.engine.agents.middlewares.document_preprocess import preprocess_content_blocks

        for msg in recent_history:
            role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", None)
            raw_content = msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", "")
            content_blocks = msg.get("content_blocks") if isinstance(msg, dict) else getattr(msg, "content_blocks", None)
            if role == "user":
                processed_blocks = await preprocess_content_blocks(content_blocks)
                messages.append(HumanMessage(content=message_content_to_langchain(raw_content, processed_blocks)))
            elif role == "assistant":
                messages.append(AIMessage(content=raw_content))

        input_data = run.input_payload or {}
        new_user_msg = input_data.get("message") if isinstance(input_data, dict) else None
        new_user_blocks = input_data.get("content_blocks") if isinstance(input_data, dict) else None
        if new_user_msg is not None or new_user_blocks:
            processed_blocks = await preprocess_content_blocks(new_user_blocks)
            messages.append(HumanMessage(content=message_content_to_langchain(new_user_msg or "", processed_blocks)))

        return messages

    async def _resolve_default_agent(self, run: Any, agent_context: dict) -> Any:
        complexity = None
        if hasattr(run, "complexity_level") and run.complexity_level is not None:
            cl = run.complexity_level
            complexity = cl.value if hasattr(cl, "value") else str(cl)
        complexity = complexity or str(agent_context.get("complexity_level", "L2"))

        from agentportcore.engine.agents.domain_tools import (
            get_knowledge_tools,
            get_sandbox_tools,
            get_web_search_tools,
        )
        from agentportcore.engine.agents.memory.tools import get_memory_tools
        from agentportcore.engine.config_loader import AgentFactory

        uid = getattr(run, "uid", "default-user")
        ctx_kb_ids = agent_context.get("kb_ids")
        if isinstance(ctx_kb_ids, str) and ctx_kb_ids:
            default_kb_ids = [x.strip() for x in ctx_kb_ids.split(",") if x.strip()]
        elif isinstance(ctx_kb_ids, list) and ctx_kb_ids:
            default_kb_ids = list(ctx_kb_ids)
        else:
            default_kb_ids = None

        domain_tools = get_memory_tools(uid=uid)
        domain_tools.extend(get_knowledge_tools(uid=uid, default_kb_ids=default_kb_ids))
        domain_tools.extend(get_web_search_tools())
        try:
            domain_tools.extend(get_sandbox_tools(uid=uid))
        except Exception as exc:
            logger.debug(f"[AgentStream] sandbox tools skipped: {exc}")

        af = AgentFactory()
        graph = await af.create(
            complexity=complexity,
            user_input=str(agent_context.get("query", "")),
            tools=domain_tools,
        )
        logger.info(
            f"[AgentStream] AgentFactory deep_agent used (complexity={complexity}, "
            f"tools={len(domain_tools)}, default_kb_ids={default_kb_ids})"
        )
        return graph

    async def consume_stream(
        self,
        agent: Any,
        messages: list,
        run: Any,
        context_dict: dict,
    ) -> AsyncIterator[tuple[AgentEventType, dict, str | None, str | None]]:
        from agentportcore.engine.agents.base import BaseAgent
        if isinstance(agent, BaseAgent):
            graph = await agent.get_graph(context=context_dict)
        else:
            graph = agent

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
        last_finish_reason: str | None = None
        conv_thread = str(run.conversation_thread_id) if run.conversation_thread_id else ""

        async for event_type, data, thread_id in self._iter_graph_events(graph, messages, config):
            if event_type is None:
                _d = data or {}
                full_content = _d.get("full_content", full_content)
                last_finish_reason = _d.get("finish_reason")
                continue
            if event_type == "chat_model_stream":
                yield AgentEventType.LOADING, {"content": data["content"]}, thread_id, None
            elif event_type == "reasoning_stream":
                yield AgentEventType.REASONING_STREAM, data, thread_id, None
            elif event_type == "tool_start":
                yield AgentEventType.TOOL_START, data, thread_id, None
            elif event_type == "tool_end":
                yield AgentEventType.TOOL_END, data, thread_id, None
            elif event_type == "custom":
                yield AgentEventType.CUSTOM, data, thread_id, None
            elif event_type == "chat_model_end":
                full_content = data["content"]
                yield AgentEventType.ASSISTANT_MESSAGE, {"content": data["content"]}, thread_id, data["content"]
            elif event_type in ("error", "recursion_exceeded"):
                err_msg = (data or {}).get("error") or "模型执行出错"
                partial = (data or {}).get("partial_content") or ""
                content = f"{partial}\n\n[执行出错] {err_msg}" if partial else f"[执行出错] {err_msg}"
                full_content = content
                yield AgentEventType.ASSISTANT_MESSAGE, {"content": content}, thread_id, content

        if last_finish_reason == "length" and full_content:
            from agentportcore.engine.infrastructure.llm_gateway.continuation import (
                continue_if_length_truncated,
            )

            continued = await continue_if_length_truncated(
                full_content, finish_reason=last_finish_reason
            )
            delta = continued[len(full_content):]
            if delta:
                yield AgentEventType.LOADING, {"content": delta}, conv_thread or None, None
            full_content = continued

        yield AgentEventType.ASSISTANT_MESSAGE, {}, None, full_content

    async def stream_agent_with_cancel(
        self,
        run: Any,
        messages: list,
        ctx: Any,
        agent_context: dict,
        agent: Any | None = None,
    ) -> AsyncIterator[tuple[AgentEventType | None, dict, str | None, str | None] | None]:
        if agent is None:
            agent = await self._resolve_default_agent(run, agent_context)

        cancel_task = safe_create_task(ctx.wait_cancelled(), name="agent_stream_cancel")

        try:
            last_output = ""
            assistant_emitted = False
            active_spans: dict[str, Any] = {}
            async for event in self.consume_stream(agent, messages, run, agent_context):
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
                if event_type == AgentEventType.ASSISTANT_MESSAGE:
                    if assistant_emitted:
                        continue
                    assistant_emitted = True
                if event_type == AgentEventType.TOOL_START:
                    await self._handle_tool_start(run, payload, active_spans)
                if event_type == AgentEventType.TOOL_END:
                    await self._handle_tool_end(payload, active_spans)
                yield event_type, payload, thread_id, output_snippet
                yield None
            if last_output and not assistant_emitted:
                yield AgentEventType.ASSISTANT_MESSAGE, {"content": last_output}, None, last_output
        finally:
            cancel_task.cancel()
            for sid, span in list(active_spans.items()):
                step_span_bridge.end_step_span(sid, success=False, output_data={"result": "finally_cleanup"})
            active_spans.clear()
            with contextlib.suppress(asyncio.CancelledError):
                await cancel_task

    async def run_dag_node(
        self,
        *,
        run_id: str,
        node: Any,
        agent_context: dict,
        inputs: dict,
        thread_id: str,
        uid: str,
        agent: Any | None = None,
    ) -> TaskResult:
        if agent is None:
            complexity = str(agent_context.get("complexity_level", "L2"))
            user_query = agent_context.get("user_query", "")
            node_desc = getattr(node, "description", None) or getattr(node, "name", "") or ""
            effective_input = user_query or node_desc or inputs.get("query", "")
            from agentportcore.engine.config_loader import AgentFactory
            af = AgentFactory()
            agent = await af.create(complexity=complexity, user_input=str(effective_input))

        ctx: dict[str, Any] = dict(agent_context)
        ctx.setdefault("subagent_depth", 0)
        ctx["subagent_depth"] = int(ctx["subagent_depth"]) + 1

        from agentportcore.engine.agents.base import BaseAgent, SubAgentDepthExceeded
        from agentportcore.engine.domain.entities.task_result import task_error, task_ok
        if isinstance(agent, BaseAgent):
            try:
                graph = await agent.get_graph(context=ctx)
            except Exception as exc:
                if isinstance(exc, SubAgentDepthExceeded):
                    await dag_state_repository.persist_node_state(
                        run_id, node.node_id, "failed",
                        error_message=f"subagent depth exceeded: {exc}",
                    )
                    return task_error(error=str(exc))
                raise
        else:
            graph = agent

        checkpointer = await get_checkpointer()
        store = await get_store()
        dag_config: dict[str, Any] = {
            "configurable": {
                "thread_id": thread_id,
                "uid": uid,
                "run_id": run_id,
            },
            "recursion_limit": 25,
        }
        if checkpointer is not None:
            dag_config["checkpointer"] = checkpointer
        if store is not None:
            dag_config["store"] = store

        _task_desc = getattr(node, "task_description", None) or getattr(node, "description", "")
        _user_query = agent_context.get("user_query", "")
        _ctx_preview = json.dumps({k: str(v)[:500] for k, v in inputs.items()}, ensure_ascii=False)

        _memory_ctx = ""
        try:
            from agentportcore.engine.application import deps

            node_agent_slug = getattr(node, "agent_slug", None) or agent_context.get("primary_agent", "")
            wm = await deps.memory_orchestration.build_context(
                agent_slug=node_agent_slug,
                current_query=f"{_user_query}\n{_task_desc}",
                conversation_thread_id=thread_id,
                uid=uid,
            )
            if wm.merged_context:
                _memory_ctx = wm.merged_context
        except Exception as _mem_exc:
            logger.debug(f"dag_node memory build failed: {_mem_exc}")

        if _user_query:
            node_input = HumanMessage(
                content=f"用户问题: {_user_query}\n任务: {_task_desc}\n上下文: {_ctx_preview}"
                + (f"\n[相关记忆]\n{_memory_ctx}" if _memory_ctx else "")
            )
        else:
            node_input = HumanMessage(
                content=f"任务: {_task_desc}\n上下文: {_ctx_preview}"
                + (f"\n[相关记忆]\n{_memory_ctx}" if _memory_ctx else "")
            )

        full_content = ""
        _last_finish_reason: str | None = None
        _recursion_exceeded = False
        _pending_batch = ""
        import time as _time
        _last_flush = _time.monotonic()
        _flush_interval = 0.05

        async def _flush_batch():
            nonlocal _pending_batch, _last_flush
            if _pending_batch:
                await event_bus.publish(run_id, AgentEventType.LOADING.value, {"content": _pending_batch})
                _pending_batch = ""
            _last_flush = _time.monotonic()

        async for event_type, data, _ in self._iter_graph_events(graph, [node_input], dag_config):
            if event_type is None:
                _d = data or {}
                full_content = _d.get("full_content", full_content)
                _last_finish_reason = _d.get("finish_reason")
                break

            if event_type == "chat_model_stream":
                full_content += data["content"]
                _pending_batch += data["content"]
                if (_time.monotonic() - _last_flush) >= _flush_interval:
                    await _flush_batch()
            elif event_type == "reasoning_stream":
                await event_bus.publish(
                    run_id,
                    AgentEventType.REASONING_STREAM.value,
                    data,
                    thread_id=thread_id,
                )
            elif event_type == "tool_start":
                await _flush_batch()
                await event_bus.publish(run_id, AgentEventType.TOOL_START.value, data, thread_id=thread_id)
            elif event_type == "tool_end":
                await _flush_batch()
                from agentportcore.engine.domain.entities.tool_result import coerce_to_llm_text
                await event_bus.publish(
                    run_id,
                    AgentEventType.TOOL_END.value,
                    {**data, "output": coerce_to_llm_text(data.get("output", ""))[:500]},
                    thread_id=thread_id,
                )
            elif event_type == "recursion_exceeded":
                _recursion_exceeded = True
                await _flush_batch()
                await event_bus.publish(
                    run_id,
                    "dag_node_recursion_exceeded",
                    {
                        "node_id": node.node_id,
                        "recursion_limit": (data or {}).get("recursion_limit"),
                        "partial_len": len((data or {}).get("partial_content", "")),
                    },
                    thread_id=thread_id,
                )
            elif event_type == "chat_model_end":
                await _flush_batch()
                full_content = data["content"]

        await _flush_batch()

        if _last_finish_reason == "length" and full_content and not _recursion_exceeded:
            from agentportcore.engine.infrastructure.llm_gateway.continuation import (
                continue_if_length_truncated,
            )

            async def _emit_cont(delta: str) -> None:
                nonlocal _pending_batch, _last_flush
                _pending_batch += delta
                if (_time.monotonic() - _last_flush) >= _flush_interval:
                    await _flush_batch()

            full_content = await continue_if_length_truncated(
                full_content, finish_reason=_last_finish_reason, emit=_emit_cont
            )
            await _flush_batch()

        await event_bus.publish(run_id, AgentEventType.DAG_NODE_DONE.value, {"node_id": node.node_id, "output_preview": full_content[:300]})
        await dag_state_repository.persist_node_state(run_id, node.node_id, "completed", output_preview=full_content[:500])

        try:
            from agentportcore.engine.agents.memory.checkpoint_service import working_memory_checkpoint

            await working_memory_checkpoint.save_checkpoint(
                run_id=run_id,
                conversation_thread_id=thread_id,
                snapshot={
                    "node_id": node.node_id,
                    "agent_slug": getattr(node, "agent_slug", ""),
                    "query": f"{_user_query}\n{_task_desc}",
                    "output_preview": full_content[:500],
                },
            )
        except Exception as cp_exc:
            logger.debug(f"dag_node {node.node_id} checkpoint save failed: {cp_exc}")

        if _recursion_exceeded:
            return task_ok(
                text=full_content,
                metadata={"recursion_exceeded": True, "truncated": True},
            )
        return task_ok(text=full_content)

    @staticmethod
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
        last_thread_id: str | None = None
        full_content = ""
        last_finish_reason: str | None = None
        _ev_count = 0
        _stream_count = 0

        try:
            async for event in graph.astream_events(
                {"messages": messages},
                config=config,
                version="v2",
            ):
                _ev_count += 1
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
                    if chunk is not None:
                        _reasoning = AgentStreamService._extract_reasoning(chunk)
                        if _reasoning:
                            yield "reasoning_stream", {"content": _reasoning}, thread_id
                        if hasattr(chunk, "content"):
                            _c_raw = chunk.content
                            _c = AgentStreamService._extract_content_text(_c_raw)
                            if _c and _c.strip():
                                _stream_count += 1
                                yield "chat_model_stream", {"content": _c}, thread_id

                elif emit_tool_events and method == "on_tool_start":
                    yield "tool_start", {
                        "tool_name": event_name,
                        "args": data.get("input") or data.get("args", {}),
                    }, thread_id

                elif emit_tool_events and method == "on_tool_end":
                    raw_out = data.get("output")
                    tool_out = (
                        str(raw_out)[:500]
                        if not isinstance(raw_out, (str, int, float, bool, list, dict, type(None)))
                        else raw_out
                    )
                    yield "tool_end", {"tool_name": event_name, "output": tool_out}, thread_id

                elif emit_custom_events and method == "on_custom_event":
                    yield "custom", _json_safe(data), thread_id

                elif method == "on_chat_model_end":
                    output = data.get("output") if isinstance(data, dict) else None
                    if isinstance(output, AIMessage):
                        _text = AgentStreamService._extract_content_text(output.content)
                        if _text:
                            full_content = _text
                            _meta = getattr(output, "response_metadata", None) or {}
                            _fr = _meta.get("finish_reason")
                            if _fr:
                                last_finish_reason = _fr
                        _acc = _run_token_usage_acc.get()
                        if _acc is not None:
                            _usage = getattr(output, "usage_metadata", None) or {}
                            _acc["input_tokens"] += int(_usage.get("input_tokens") or 0)
                            _acc["output_tokens"] += int(_usage.get("output_tokens") or 0)
                            _acc["total_tokens"] += int(_usage.get("total_tokens") or 0)
                            _acc["calls"] = _acc.get("calls", 0) + 1

                elif emit_chain_end and method == "on_chain_end" and event_name == "LangGraph":
                    output = data.get("output") if isinstance(data, dict) else None
                    if isinstance(output, dict):
                        msgs = output.get("messages", [])
                        if msgs:
                            last_msg = msgs[-1]
                            if isinstance(last_msg, AIMessage):
                                _text = AgentStreamService._extract_content_text(last_msg.content)
                                if _text:
                                    full_content = _text
                    if full_content:
                        yield "chat_model_end", {"message": full_content, "content": full_content}, thread_id

        except Exception as exc:
            from langgraph.errors import GraphRecursionError

            if isinstance(exc, GraphRecursionError):
                yield (
                    "recursion_exceeded",
                    {
                        "error": str(exc),
                        "partial_content": full_content,
                        "recursion_limit": config.get("recursion_limit"),
                    },
                    thread_id,
                )
                logger.warning(
                    f"[_iter] graph recursion limit reached "
                    f"(limit={config.get('recursion_limit')}), "
                    f"returning partial content len={len(full_content)}"
                )
            else:
                logger.error("[_iter ERROR] exception: {}", repr(exc), exc_info=True)
                yield (
                    "error",
                    {
                        "error": str(exc),
                        "partial_content": full_content,
                        "error_type": type(exc).__name__,
                    },
                    thread_id,
                )

        logger.debug(
            f"[_iter SUMMARY] events={_ev_count}, stream_chunks={_stream_count}, "
            f"full_content_len={len(full_content)}, finish_reason={last_finish_reason}, "
            f"full_content_preview={full_content[:100]!r}"
        )
        yield None, {"full_content": full_content, "finish_reason": last_finish_reason}, None

    async def _handle_tool_start(self, run: Any, payload: dict, active_spans: dict[str, Any]) -> None:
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
            elif result.status in (ApprovalStatus.REJECTED, ApprovalStatus.TIMEOUT, ApprovalStatus.CANCELLED):
                await self._finalize_terminated_step(
                    run, step_id, tool_name, active_spans, result.status.name.lower(), result
                )
                raise _TerminatedByHITL(result.status.name)

    async def _finalize_terminated_step(
        self,
        run: Any,
        step_id: str,
        tool_name: str,
        active_spans: dict[str, Any],
        reason: str,
        result: Any,
    ) -> None:
        await step_tracer.complete_step(step_id, output_data={"result": reason, "comment": getattr(result, "approver_comment", "")})
        step_span_bridge.end_step_span(step_id, success=False, output_data={"result": reason})
        active_spans.pop(step_id, None)
        await event_bus.publish(
            str(run.id),
            f"approval_{reason}",
            {"tool": tool_name},
        )

    async def _handle_tool_end(self, payload: dict, active_spans: dict[str, Any]) -> None:
        tool_name = payload.get("tool_name", "")
        from agentportcore.engine.domain.entities.tool_result import coerce_to_llm_text
        output_preview = coerce_to_llm_text(payload.get("output", ""))[:500]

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
                str(payload.get("run_id", "")),
                StepType.TOOL_END,
                agent_id="unknown",
                input_data={"tool_name": tool_name},
            )
            await step_tracer.complete_step(step_id, output_data={"preview": output_preview})


class _TerminatedByHITL(Exception):
    def __init__(self, status: str) -> None:
        super().__init__(f"HITL terminated: {status}")
        self.status = status


agent_stream_service = AgentStreamService()
