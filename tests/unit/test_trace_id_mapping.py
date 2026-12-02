from __future__ import annotations

import asyncio
import re
import types

import pytest

from agentportcore.engine.infrastructure.observability.otel_tracer import (
    inject_tracecontext_to_a2a,
    run_id_to_trace_id_hex,
    tracer,
)

_HEX32 = re.compile(r"^[0-9a-f]{32}$")


class TestRunIdToTraceIdMapping:
    """run_id -> 32-hex OTel trace_id 映射不变量：Tempo / Langfuse / 审计三系统关联的唯一枢纽。"""

    def test_deterministic_and_32hex_format(self):
        h = run_id_to_trace_id_hex("run-abc-123")
        assert _HEX32.match(h), h
        assert run_id_to_trace_id_hex("run-abc-123") == h
        assert run_id_to_trace_id_hex("run-abc-123") == h

    def test_distinct_run_ids_map_distinct(self):
        ids = [f"run-{i}" for i in range(30)]
        mapped = {run_id_to_trace_id_hex(i) for i in ids}
        assert len(mapped) == 30

    def test_unicode_run_id_still_32hex(self):
        assert _HEX32.match(run_id_to_trace_id_hex("运行-中文-run_42"))


class TestConsumersUseSameMapping:
    """根 OTel span / A2A traceparent 注入 / trace-view 跳转必须共用同一映射，不得各算各的。"""

    def test_root_otel_span_carries_mapped_trace_id(self, monkeypatch):
        import opentelemetry.trace as otrace
        from opentelemetry.trace import NonRecordingSpan

        captured: dict = {}

        class FakeTracer:
            def start_span(self, name, context=None, attributes=None):
                captured["name"] = name
                captured["context"] = context
                return NonRecordingSpan(otrace.INVALID_SPAN_CONTEXT)

        monkeypatch.setattr(otrace, "get_tracer", lambda *a, **k: FakeTracer())
        monkeypatch.setattr(tracer, "_mode", "otlp")
        monkeypatch.setattr(tracer, "_enabled", True)
        try:
            run_id = "run-p1-root-span-mapping"
            span = tracer.start_span("root.p1", trace_id=run_id, attributes={"k": "v"})
            ctx = captured.get("context")
            assert ctx is not None
            sc = otrace.get_current_span(ctx).get_span_context()
            assert sc.is_valid
            assert sc.trace_id == int(run_id_to_trace_id_hex(run_id), 16)
            tracer.end_span(span)
        finally:
            monkeypatch.setattr(tracer, "_mode", "simple")
            monkeypatch.setattr(tracer, "_enabled", True)

    def test_inject_traceparent_uses_same_mapping(self):
        run_id = "run-p1-a2a-xyz"
        headers = inject_tracecontext_to_a2a({}, trace_id=run_id)
        tp = headers["traceparent"]
        parts = tp.split("-")
        assert parts[0] == "00"
        assert parts[1] == run_id_to_trace_id_hex(run_id)
        assert parts[3] == "01"
        assert run_id[:24] in headers["tracestate"]

    def test_inject_without_trace_id_still_valid_hex(self):
        headers = inject_tracecontext_to_a2a({})
        parts = headers["traceparent"].split("-")
        assert _HEX32.match(parts[1])
        assert len(parts[2]) == 16

    def test_trace_view_links_use_mapped_otel_trace_id(self, monkeypatch):
        from agentportcore.engine.server.routers import observability as obs_router

        class FakeSettings:
            grafana_base_url = "http://grafana:3000"
            langfuse_project_id = "proj-1"
            langfuse_base_url = "http://langfuse:3001"
            admin_console_base_url = "http://admin:5173"

        monkeypatch.setattr(obs_router, "get_settings", lambda: FakeSettings())

        run_id = "run-traceview-consistency"
        import json

        resp = asyncio.run(obs_router.trace_view_links(run_id))
        body = json.loads(resp.body)

        assert body["run_id"] == run_id
        assert body["otel_trace_id"] == run_id_to_trace_id_hex(run_id)
        links = body["links"]
        assert run_id_to_trace_id_hex(run_id) in links["grafana_tempo"]
        assert run_id in links["langfuse"]
        assert run_id in links["audit_console"]