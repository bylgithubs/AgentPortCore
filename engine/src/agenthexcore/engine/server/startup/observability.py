from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from agenthexcore.engine.config.settings import Settings


def init_observability(settings: Settings) -> None:
    from agenthexcore.engine.infrastructure.observability.otel_tracer import tracer

    tracer.initialize(settings.otel_exporter)
    if settings.langsmith_enabled:
        try:
            from agenthexcore.engine.infrastructure.observability.otel_tracer import setup_langsmith

            setup_langsmith(project=settings.langsmith_project)
        except Exception as exc:
            logger.warning(f"LangSmith setup failed: {exc}")
    if settings.langfuse_enabled:
        try:
            from agenthexcore.engine.infrastructure.observability.otel_tracer import setup_langfuse

            setup_langfuse(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key,
                base_url=settings.langfuse_base_url,
            )
            logger.info(f"Langfuse enabled: base_url={settings.langfuse_base_url}")
        except Exception as exc:
            logger.warning(f"Langfuse setup failed: {exc}")
