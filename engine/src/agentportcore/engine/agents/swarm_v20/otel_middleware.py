"""OTel middleware for LangGraph swarm_v20 — with_listeners 适配层.

通过 LangGraph CompiledStateGraph.with_listeners(on_start/on_end/on_error)
在 swarm_v20 整个 graph 执行前后自动创建 OTel Span.

⚠️ LangGraph 1.2+ with_listeners 限制:
  with_listeners 只在最顶层 chain ("LangGraph") 触发, 内部 node (route / subgraph agent)
  不会单独触发 listener — 这是 LangGraph 的设计行为.
  本模块为 graph 级 run 提供根 Span; node 级别 Span 需在 route.py 的 route_node() 内
  手动用 tracer.start_span / end_span 包裹 (见 swarm_v20/route.py 的 route_node 实现).

Span 层级 (实际):
  swarm_v20.node.chain.LangGraph  (根 Span — 每次完整 run 一个)
    └─ [route.py 内手动 start_span("swarm_v20.route.{agent}") for each agent dispatch]

依赖:
  - agentportcore.engine.infrastructure.observability.otel_tracer.tracer (已有单例)
  - LangGraph 1.2+ with_listeners API

Usage:
  from agentportcore.engine.agents.swarm_v20.otel_middleware import attach_otel_listeners
  compiled = await build_swarm_graph()
  compiled_with_otel = attach_otel_listeners(compiled)
"""

import time
from typing import Any

from loguru import logger


def attach_otel_listeners(compiled_graph: Any) -> Any:
    """绑定 OTel before_agent/after_agent 生命周期钩子到 compiled LangGraph.

    LangGraph with_listeners 回调签名:
      on_start(run_obj: Run, config: RunnableConfig | None = None)
      on_end(run_obj: Run, config: RunnableConfig | None = None)
      on_error(run_obj: Run, config: RunnableConfig | None = None)

    Span 命名:
      swarm_v20.node.{run_type}.{node_name}  —  route / subgraph agent / deep_agent 各自区分
    """
    try:
        from langchain_core.tracers.schemas import Run
    except Exception:
        try:
            from langsmith.schemas import Run  # type: ignore
        except Exception:
            logger.warning("[otel] Run schema not available — OTel listeners skipped")
            return compiled_graph

    try:
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

        _span_store: dict[str, Any] = {}

        def _on_start(run_obj: Run, config: Any = None) -> None:
            try:
                node_name = run_obj.name or "unknown"
                run_type = run_obj.run_type or "unknown"
                span_name = f"swarm_v20.node.{run_type}.{node_name}"

                attrs = {
                    "node.name": node_name,
                    "node.run_type": run_type,
                    "run.id": str(run_obj.id),
                    "run.trace_id": str(run_obj.trace_id) if run_obj.trace_id else "",
                    "run.parent_id": str(run_obj.parent_run_id) if run_obj.parent_run_id else "",
                }
                if run_obj.tags:
                    attrs["run.tags"] = ",".join(run_obj.tags[:10])

                _tid = None
                if isinstance(config, dict):
                    _tid = (config.get("metadata") or {}).get("thread_id") or (config.get("configurable") or {}).get("thread_id")
                span = tracer.start_span(span_name, trace_id=_tid, attributes=attrs)
                _span_store[str(run_obj.id)] = span
            except Exception as exc:
                logger.debug(f"[otel] on_start hook error: {exc}")

        def _on_end(run_obj: Run, config: Any = None) -> None:
            try:
                span = _span_store.pop(str(run_obj.id), None)
                if span is None:
                    return
                span.set_attribute("node.success", True)
                duration_ms = (
                    (run_obj.end_time - run_obj.start_time).total_seconds() * 1000
                    if run_obj.end_time and run_obj.start_time
                    else 0.0
                )
                span.set_attribute("node.latency_ms", round(duration_ms, 2))
                if run_obj.outputs:
                    out_keys = list(run_obj.outputs.keys())[:5]
                    span.set_attribute("node.output_keys", ",".join(str(k) for k in out_keys))
                tracer.end_span_safe(span)
            except Exception as exc:
                logger.debug(f"[otel] on_end hook error: {exc}")

        def _on_error(run_obj: Run, config: Any = None) -> None:
            try:
                span = _span_store.pop(str(run_obj.id), None)
                if span is None:
                    return
                span.set_attribute("node.success", False)
                if run_obj.error:
                    span.set_attribute("node.error", str(run_obj.error)[:500])
                span.add_event("node_error", {"error": str(run_obj.error)[:300] if run_obj.error else "unknown"})
                tracer.end_span_safe(span)
            except Exception as exc:
                logger.debug(f"[otel] on_error hook error: {exc}")

        return compiled_graph.with_listeners(
            on_start=_on_start,
            on_end=_on_end,
            on_error=_on_error,
        )
    except Exception as exc:
        logger.warning(f"[otel] attach_otel_listeners failed — graph returned as-is: {exc}")
        return compiled_graph