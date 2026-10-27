"""OTel 可观测性 Middleware（LangChain AgentMiddleware 子类）

职责：
- awrap_tool_call: 每个 tool 调用包裹独立 span
- awrap_model_call: 每次 LLM 调用包裹独立 span（与 provider_gateway 层级 span 互补）

Span 层级（contextvars 自动形成父子关系）：
  run.{run_id}                ← RunTraceContext (顶层)
    ├── dag_plan.{plan_type}  ← run_executor DAG 执行
    │   └── llm_call.{provider} ← provider_gateway (infrastructure 层)
    │   └── tool_call.{name}    ← OTelToolMiddleware ✨ (agents 层)
    └── create_chat_run        ← run_service 入口
"""

from __future__ import annotations

import time

try:
    from langchain.agents.middleware.types import AgentMiddleware
except ImportError:
    from agentportcore.engine.agents.middlewares.base_chain import BaseMiddleware as AgentMiddleware


def _get_tracer():
    from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

    return tracer


class OTelToolMiddleware(AgentMiddleware):
    """LangGraph tool 调用 span 包装

    在 `awrap_tool_call` 里 start span，包裹 handler 执行，finally 里 end span。
    span 自动挂到 contextvars 链上，成为当前活跃 span 的 child。
    """

    name = "otel_tool"

    async def awrap_tool_call(self, request, handler):
        tool_name = getattr(getattr(request, "tool_call", None), "name", "unknown_tool")
        tool_args = getattr(getattr(request, "tool_call", None), "args", {}) or {}

        span = _get_tracer().start_span(
            f"tool_call.{tool_name}",
            attributes={
                "tool.name": tool_name,
                "tool.arg_keys": ",".join(str(k) for k in tool_args)[:200] if tool_args else "",
                "tool.has_tool_obj": request.tool is not None,
            },
        )
        start = time.time()
        try:
            result = await handler(request)
            elapsed_ms = (time.time() - start) * 1000
            span.add_event(
                "tool_call.success",
                {"tool.elapsed_ms": round(elapsed_ms, 1)},
            )
            return result
        except Exception as exc:
            elapsed_ms = (time.time() - start) * 1000
            span.record_exception(exc)
            span.set_attribute("tool.elapsed_ms", round(elapsed_ms, 1))
            raise
        finally:
            _get_tracer().end_span(span)


class OTelModelMiddleware(AgentMiddleware):
    """LangGraph agent 内部 LLM 调用 span 包装

    与 provider_gateway 的 llm_call.{provider} span 互补：
    - provider_gateway span: infrastructure 层，覆盖所有 LLM 入口
    - OTelModelMiddleware span: agents 层，只覆盖 agent graph 内部调用

    两者在同一 contextvars 链上，形成嵌套。
    """

    name = "otel_model"

    async def awrap_model_call(self, request, handler):
        model_name = getattr(request, "model_name", None) or "default"
        messages = getattr(getattr(request, "input", None), "messages", None) or []

        span = _get_tracer().start_span(
            f"agent_llm.{model_name}",
            attributes={
                "agent.model_name": model_name,
                "agent.message_count": len(messages),
            },
        )
        start = time.time()
        try:
            response = await handler(request)
            elapsed_ms = (time.time() - start) * 1000
            usage = getattr(response, "usage_metadata", None) or {}
            span.add_event(
                "agent_llm.success",
                {
                    "agent_llm.elapsed_ms": round(elapsed_ms, 1),
                    "agent_llm.input_tokens": usage.get("input_tokens", 0),
                    "agent_llm.output_tokens": usage.get("output_tokens", 0),
                },
            )
            return response
        except Exception as exc:
            elapsed_ms = (time.time() - start) * 1000
            span.record_exception(exc)
            span.set_attribute("agent_llm.elapsed_ms", round(elapsed_ms, 1))
            raise
        finally:
            _get_tracer().end_span(span)
