from __future__ import annotations

import contextvars
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TraceContext:
    trace_id: str
    parent_span_id: str | None = None
    root_run_id: str | None = None
    propagated_from: str | None = None
    baggage: dict[str, str] = field(default_factory=dict)

    def to_w3c_traceparent(self) -> str:
        version = "00"
        tid = self.trace_id.replace("-", "")[:32].ljust(32, "0")
        sid = (self.parent_span_id or uuid.uuid4().hex)[:16].ljust(16, "0")
        flags = "01"
        return f"{version}-{tid}-{sid}-{flags}"

    def to_headers(self) -> dict[str, str]:
        headers = {"traceparent": self.to_w3c_traceparent()}
        if self.baggage:
            parts = [f"{k}={v}" for k, v in self.baggage.items()]
            headers["tracestate"] = ",".join(parts)
        if self.root_run_id:
            headers["x-agentportcore-root-run"] = self.root_run_id
        return headers

    @classmethod
    def from_traceparent(cls, traceparent: str) -> TraceContext:
        parts = traceparent.split("-")
        if len(parts) >= 2:
            return cls(trace_id=parts[1], parent_span_id=parts[2] if len(parts) > 2 else None)
        return cls(trace_id=uuid.uuid4().hex)

    def child(self, span_id: str | None = None) -> TraceContext:
        return TraceContext(
            trace_id=self.trace_id,
            parent_span_id=span_id or uuid.uuid4().hex[:16],
            root_run_id=self.root_run_id,
            propagated_from=self.propagated_from,
            baggage=dict(self.baggage),
        )


_current_trace: contextvars.ContextVar[TraceContext | None] = contextvars.ContextVar("current_trace", default=None)


class A2ATracePropagator:
    """A2A Federation 跨链路 OTel Trace Context 传播

    确保子 Agent / 远程 A2A Agent 的 Trace 能正确关联到父 Run Trace。
    实现 W3C Trace Context + AgentPortCore 自定义 baggage 传播。
    """

    _instance: A2ATracePropagator | None = None

    def __new__(cls) -> A2ATracePropagator:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def new_trace(self, run_id: str, *, baggage: dict[str, str] | None = None) -> TraceContext:
        ctx = TraceContext(
            trace_id=run_id.replace("-", "")[:32] or uuid.uuid4().hex[:32],
            root_run_id=run_id,
            baggage=baggage or {"service": "agentportcore"},
        )
        _current_trace.set(ctx)
        return ctx

    def get_current(self) -> TraceContext | None:
        return _current_trace.get()

    def propagate_to_a2a_task(
        self,
        *,
        parent_run_id: str,
        child_agent_id: str,
        a2a_task_id: str,
    ) -> dict[str, str]:
        current = self.get_current()
        if current is None:
            current = self.new_trace(parent_run_id)

        child_ctx = current.child()
        child_ctx.baggage.update(
            {
                "parent_run_id": parent_run_id,
                "child_agent_id": child_agent_id,
                "a2a_task_id": a2a_task_id,
            }
        )
        _current_trace.set(child_ctx)
        return child_ctx.to_headers()

    def extract_from_incoming(
        self,
        *,
        traceparent: str | None = None,
        root_run_id: str | None = None,
        baggage: dict[str, str] | None = None,
    ) -> TraceContext:
        if traceparent:
            ctx = TraceContext.from_traceparent(traceparent)
        else:
            ctx = TraceContext(trace_id=uuid.uuid4().hex[:32])
        ctx.root_run_id = root_run_id or ctx.root_run_id
        if baggage:
            ctx.baggage.update(baggage)
        _current_trace.set(ctx)
        return ctx

    def snapshot(self) -> dict[str, Any]:
        ctx = self.get_current()
        if ctx is None:
            return {"active": False}
        return {
            "active": True,
            "trace_id": ctx.trace_id,
            "parent_span_id": ctx.parent_span_id,
            "root_run_id": ctx.root_run_id,
            "baggage": ctx.baggage,
        }


a2a_trace_propagator = A2ATracePropagator()
