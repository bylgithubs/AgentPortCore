from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.config.settings import Settings


async def init_protocol_stack(settings: Settings) -> None:
    if settings.mcp_enabled:
        from agentportcore.engine.protocol.mcp_server import mcp_server_manager

        mcp_server_manager.build_agent_tools()
        logger.info(f"MCP Server enabled: transport={settings.mcp_server_transport}")

    if settings.a2a_enabled:
        from agentportcore.engine.application.deps import a2a_task_repository, event_bus
        from agentportcore.engine.application.deps import logger as _app_logger
        from agentportcore.engine.application.use_cases import run_service
        from agentportcore.engine.protocol.a2a import a2a_service

        base = f"http://{settings.app_host}:{settings.app_port}"
        a2a_service.configure(
            run_service=run_service,
            event_bus=event_bus,
            task_repository=a2a_task_repository,
            logger=_app_logger,
        )
        a2a_service.build_internal_agent_cards(base)
        await a2a_service.initialize()
        logger.info(f"A2A Service enabled: {len(a2a_service.list_agent_cards())} agent cards")

    if settings.agui_enabled:
        logger.info("AG-UI protocol layer enabled (standardizing event streams)")

    if settings.mcp_enabled or settings.a2a_enabled:
        from agentportcore.engine.protocol.protocol_aligner import get_protocol_aligner

        aligner = get_protocol_aligner()
        report = aligner.enrich_all()
        if report.a2a_enriched_count or report.mcp_enriched_count:
            logger.info(
                "ProtocolAligner enrich: a2a=%d mcp=%d errors=%d",
                report.a2a_enriched_count, report.mcp_enriched_count, len(report.errors),
            )
