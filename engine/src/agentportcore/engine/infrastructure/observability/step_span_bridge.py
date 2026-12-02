from __future__ import annotations

import contextlib
import contextvars
from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.value_objects.step import StepType
from agentportcore.engine.infrastructure.observability.otel_tracer import SimpleSpan, tracer
from agentportcore.engine.infrastructure.observability.step_tracer import create_step

_step_to_span: contextvars.ContextVar[dict[str, SimpleSpan]] = contextvars.ContextVar("step_to_span", default=None)


def _get_span_map() -> dict[str, SimpleSpan]:
    m = _step_to_span.get()
    if m is None:
        m = {}
        _step_to_span.set(m)
    return m


class StepSpanBridge:
    """IETF Step Trace → OTel Span 单向导出器（Step 为主源）

    业务审计事实源为 Postgres AgentRunStep，OTel Span 仅为技术链路附属视图。
    每个 Run Step 单向导出为标准 OTel Span（无 OTel → Step 反向回写）：
      Step.create()   → start_span() → 写入 IETF Step 字段为 OTel attributes
      Step.complete() → end_span()   → 结束 Span，业务字段仅从 Step 侧上报
    """

    def __init__(self) -> None:
        self._enabled = get_settings().otel_step_span_export

    def step_type_to_span_name(self, step_type: StepType, agent_id: str | None = None) -> str:
        base = step_type.value if isinstance(step_type, StepType) else str(step_type)
        if agent_id:
            return f"agentportcore.step.{base}.{agent_id}"
        return f"agentportcore.step.{base}"

    def start_step_span(
        self,
        step_id: str,
        *,
        run_id: str,
        step_type: StepType,
        agent_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> SimpleSpan | None:
        if not self._enabled:
            return None

        span_name = self.step_type_to_span_name(step_type, agent_id)
        attrs: dict[str, Any] = {
            "agentportcore.run_id": run_id,
            "agentportcore.step_id": step_id,
            "agentportcore.step_type": step_type.value if isinstance(step_type, StepType) else str(step_type),
            "ietf.trace_id": run_id,
            "service.name": "agentportcore",
            **(attributes or {}),
        }
        span = tracer.start_span(span_name, trace_id=run_id, attributes=attrs)

        span_map = _get_span_map()
        span_map[step_id] = span
        return span

    def end_step_span(
        self,
        step_id: str,
        *,
        success: bool = True,
        output_data: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        if not self._enabled:
            return

        span_map = _get_span_map()
        span = span_map.pop(step_id, None)
        if span is None:
            return

        if output_data:
            for k, v in output_data.items():
                with contextlib.suppress(Exception):
                    span.set_attribute(f"agentportcore.output.{k}", str(v)[:1000])

        if error:
            span.record_exception(error)
        elif not success:
            span.set_attribute("agentportcore.success", False)
            span.status = "ERROR"
        else:
            span.set_attribute("agentportcore.success", True)

        tracer.end_span(span)

    async def attach_step_to_span(
        self,
        *,
        run_id: str,
        step_type: StepType,
        agent_id: str | None = None,
        input_data: dict | None = None,
    ) -> tuple[str, SimpleSpan | None]:
        step_id = await create_step(run_id, step_type, agent_id=agent_id, input_data=input_data)
        span = self.start_step_span(
            step_id,
            run_id=run_id,
            step_type=step_type,
            agent_id=agent_id,
            attributes={"input_data_keys": list((input_data or {}).keys())[:10]},
        )
        return step_id, span

    def snapshot(self) -> dict[str, Any]:
        active = _get_span_map()
        return {
            "enabled": self._enabled,
            "active_spans": len(active),
            "mode": tracer.get_mode(),
        }


step_span_bridge = StepSpanBridge()
