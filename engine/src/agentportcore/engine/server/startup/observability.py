from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.config.settings import Settings


def init_observability(settings: Settings) -> None:
    from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

    tracer.initialize(settings.otel_exporter)

    if settings.otel_exporter == "otlp":
        _init_otlp_metrics()

    if settings.metrics_prometheus_export:
        try:
            from agentportcore.engine.infrastructure.observability.metrics_prometheus import metrics_adapter

            metrics_adapter.enable_prometheus()
        except Exception as exc:
            logger.warning(f"Prometheus metrics enable failed: {exc}")

    if settings.langsmith_enabled:
        try:
            from agentportcore.engine.infrastructure.observability.otel_tracer import setup_langsmith

            setup_langsmith(
                api_key=settings.langsmith_api_key.get_secret_value() if settings.langsmith_api_key else None,
                project=settings.langsmith_project,
            )
        except Exception as exc:
            logger.warning(f"LangSmith setup failed: {exc}")
    if settings.langfuse_enabled:
        try:
            from agentportcore.engine.infrastructure.observability.otel_tracer import setup_langfuse

            setup_langfuse(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key.get_secret_value() if settings.langfuse_secret_key else None,
                base_url=settings.langfuse_base_url,
            )
            logger.info(f"Langfuse enabled: base_url={settings.langfuse_base_url}")
        except Exception as exc:
            logger.warning(f"Langfuse setup failed: {exc}")


def _init_otlp_metrics() -> None:
    import os

    try:
        from opentelemetry import metrics
        from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (
            OTLPMetricExporter,
        )
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
    except ImportError as exc:
        logger.warning(f"OTLP metrics exporter unavailable: {exc}")
        return

    _service_name = os.environ.get("OTEL_SERVICE_NAME", "agentportcore")
    _endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4317")

    try:
        resource = Resource.create({"service.name": _service_name})
        exporter = OTLPMetricExporter(endpoint=_endpoint, insecure=True)
        reader = PeriodicExportingMetricReader(exporter, export_interval_millis=15000)
        provider = MeterProvider(resource=resource, metric_readers=[reader])
        metrics.set_meter_provider(provider)
        logger.info(f"OTLP metrics exporter initialized: endpoint={_endpoint}")
    except Exception as exc:
        logger.warning(f"OTLP metrics exporter init failed: {exc}")