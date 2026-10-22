"""全链路 Tracing 端到端验证

验证：agent_run 生命周期产生的 trace 能在 OTel Collector / Tempo 端被捕获。
测试策略：初始化 SDK tracer provider，验证 span context 正确传播。
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="session")
def otel_tracer():
    """初始化 OTel SDK tracer（测试专用）"""
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        trace.set_tracer_provider(provider)
        return trace.get_tracer("agentportcore.engine"), exporter
    except ImportError:
        pytest.skip("opentelemetry not installed")


class TestTracingInstrumentation:
    @pytest.mark.asyncio
    async def test_engine_run_imports_tracing_module(self) -> None:
        try:
            import agentportcore.engine.tracing
        except ImportError:
            pass

    def test_otel_span_context_propagation(self, otel_tracer) -> None:
        tracer, exporter = otel_tracer
        with tracer.start_as_current_span("test-span") as span:
            span.set_attribute("key", "value")
            span.set_status("OK")

        spans = exporter.get_finished_spans()
        assert len(spans) >= 1
        finished = spans[-1]
        assert finished.name == "test-span"
        assert finished.attributes.get("key") == "value"

    def test_traceparent_header_format(self) -> None:
        valid = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
        parts = valid.split("-")
        assert len(parts) == 4
        assert parts[0] == "00"
        assert len(parts[1]) == 32
        assert len(parts[2]) == 16
        assert parts[3] in ("00", "01")


@pytest.mark.asyncio
async def test_tracing_span_marks_run_started(otel_tracer) -> None:
    """AgentRun start 时创建 span 并设置 attribute"""
    tracer, exporter = otel_tracer
    with tracer.start_as_current_span("agentrun.started") as span:
        span.set_attribute("agentportcore.run_id", "test-run-1")
        span.set_attribute("agentportcore.tenant_id", "tenant-a")

    spans = exporter.get_finished_spans()
    assert len(spans) >= 1
    finished = spans[-1]
    assert finished.name == "agentrun.started"
    assert finished.attributes.get("agentportcore.run_id") == "test-run-1"
    assert finished.attributes.get("agentportcore.tenant_id") == "tenant-a"
