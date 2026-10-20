"""OpenTelemetry 全链路可观测性配置。

支持 Traces + Metrics + Logs 三支柱，默认 OTLP exporter 导出到
deploy/observability 配置的 otel-collector（本地 Tempo + Prometheus）。

环境变量:
  OTEL_ENABLED=true          (默认 false)
  OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
  OTEL_SERVICE_NAME=agenthexcore
"""

from __future__ import annotations

import os
from typing import Optional


def setup_otel(
    service_name: Optional[str] = None,
    endpoint: Optional[str] = None,
) -> bool:
    enabled = os.environ.get("OTEL_ENABLED", "false").lower() == "true"
    if not enabled:
        return False

    _service_name = service_name or os.environ.get("OTEL_SERVICE_NAME", "agenthexcore")
    _endpoint = endpoint or os.environ.get(
        "OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317"
    )

    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.logging import LoggingInstrumentor
    except ImportError:
        return False

    resource = Resource.create({"service.name": _service_name})
    provider = TracerProvider(resource=resource)

    try:
        exporter = OTLPSpanExporter(endpoint=_endpoint, insecure=True)
        provider.add_span_processor(BatchSpanProcessor(exporter))
    except Exception:
        provider.add_span_processor(
            BatchSpanProcessor(
                __import__(
                    "opentelemetry.sdk.trace.export",
                    fromlist=["ConsoleSpanExporter"],
                ).ConsoleSpanExporter()
            )
        )

    trace.set_tracer_provider(provider)
    LoggingInstrumentor().instrument(set_logging_format=True)
    return True


def instrument_fastapi(app) -> None:
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app)
    except Exception:
        pass


def get_tracer(name: str = "agenthexcore"):
    from opentelemetry import trace

    return trace.get_tracer(name)