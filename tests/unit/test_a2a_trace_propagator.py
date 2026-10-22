from __future__ import annotations

import pytest
from agentportcore.engine.protocol.a2a_trace import (
    A2ATracePropagator,
    TraceContext,
    _current_trace,
    a2a_trace_propagator,
)


@pytest.fixture(autouse=True)
def _clear_each():
    _current_trace.set(None)
    a2a_trace_propagator._instance = None
    yield
    _current_trace.set(None)


class TestTraceContext:
    def test_to_w3c_traceparent(self):
        ctx = TraceContext(trace_id="abc123def4567890abc123def4567890")
        tp = ctx.to_w3c_traceparent()
        assert tp.startswith("00-")
        assert tp.endswith("-01")
        parts = tp.split("-")
        assert len(parts) == 4
        assert len(parts[1]) == 32
        assert len(parts[2]) == 16

    def test_from_traceparent(self):
        tp = "00-abc123def4567890abcdef1234567890-1234567890abcdef-01"
        ctx = TraceContext.from_traceparent(tp)
        assert ctx.trace_id == "abc123def4567890abcdef1234567890"
        assert ctx.parent_span_id == "1234567890abcdef"

    def test_to_headers(self):
        ctx = TraceContext(trace_id="trace123", root_run_id="run_abc")
        headers = ctx.to_headers()
        assert "traceparent" in headers
        assert "x-agentportcore-root-run" in headers
        assert headers["x-agentportcore-root-run"] == "run_abc"

    def test_child_creates_new_span(self):
        ctx = TraceContext(trace_id="same_trace", root_run_id="root")
        child = ctx.child()
        assert child.trace_id == ctx.trace_id
        assert child.parent_span_id != ctx.parent_span_id or ctx.parent_span_id is None
        assert child.root_run_id == ctx.root_run_id


class TestA2ATracePropagator:
    def test_new_trace(self):
        prop = A2ATracePropagator()
        ctx = prop.new_trace("run_001")
        assert ctx.trace_id is not None
        assert ctx.root_run_id == "run_001"

    def test_propagate_to_a2a_task(self):
        prop = A2ATracePropagator()
        prop.new_trace("parent_run")
        headers = prop.propagate_to_a2a_task(
            parent_run_id="parent_run",
            child_agent_id="SubAgent",
            a2a_task_id="task_xyz",
        )
        assert "traceparent" in headers
        assert "tracestate" in headers or "baggage" in headers

        current = prop.get_current()
        assert current is not None
        assert current.baggage.get("parent_run_id") == "parent_run"
        assert current.baggage.get("a2a_task_id") == "task_xyz"

    def test_extract_from_incoming(self):
        prop = A2ATracePropagator()
        incoming_ctx = prop.extract_from_incoming(
            traceparent="00-abcdef1234567890abcdef1234567890-1234567890abcdef-01",
            root_run_id="external_root",
        )
        assert incoming_ctx.trace_id == "abcdef1234567890abcdef1234567890"
        assert incoming_ctx.root_run_id == "external_root"

    def test_snapshot_no_active(self):
        prop = A2ATracePropagator()
        snap = prop.snapshot()
        assert snap["active"] is False

    def test_snapshot_active(self):
        prop = A2ATracePropagator()
        prop.new_trace("run_snap")
        snap = prop.snapshot()
        assert snap["active"] is True
        assert snap["trace_id"] is not None
        assert snap["root_run_id"] == "run_snap"

    def test_singleton(self):
        p1 = A2ATracePropagator()
        p2 = A2ATracePropagator()
        assert p1 is p2
