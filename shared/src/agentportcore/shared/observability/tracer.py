from __future__ import annotations

from agentportcore.shared.config.settings import get_settings

_tracer = None


def get_tracer():
    global _tracer
    if _tracer is None:
        s = get_settings()
        if s.OTEL_ENABLED:
            try:
                from opentelemetry import trace
                from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
                from opentelemetry.sdk.resources import Resource
                from opentelemetry.sdk.trace import TracerProvider
                from opentelemetry.sdk.trace.export import BatchSpanProcessor

                resource = Resource.create({"service.name": "agentportcore"})
                provider = TracerProvider(resource=resource)
                provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=s.OTEL_ENDPOINT)))
                trace.set_tracer_provider(provider)
                _tracer = trace.get_tracer("agentportcore")
            except ImportError:
                _tracer = _NoOpTracer()
        else:
            _tracer = _NoOpTracer()
    return _tracer


def _augment_attrs(attributes: dict | None = None) -> dict:
    attrs = dict(attributes) if attributes else {}
    try:
        s = get_settings()
        attrs.setdefault("engine_slug", s.ENGINE_SLUG)
        attrs.setdefault("service.name", f"agentportcore-{s.ENGINE_SLUG}")
    except Exception:
        pass
    return attrs


def start_span(name: str, attributes: dict | None = None):
    return get_tracer().start_span(name, _augment_attrs(attributes))


class _NoOpSpan:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def set_attribute(self, key: str, value):
        pass


class _NoOpTracer:
    def start_span(self, name: str, attributes: dict | None = None) -> _NoOpSpan:
        _augment_attrs(attributes)
        return _NoOpSpan()
