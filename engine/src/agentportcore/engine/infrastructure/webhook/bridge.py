from __future__ import annotations

from agentportcore.engine.infrastructure.event_bus import event_bus
from agentportcore.engine.infrastructure.webhook.dispatcher import dispatch_event
from loguru import logger

_webhook_bridge_registered = False


def register_webhook_bridge() -> None:
    global _webhook_bridge_registered
    if _webhook_bridge_registered:
        return

    async def _on_event_published(run_id: str, event_type: str, payload: dict) -> None:
        try:
            n = await dispatch_event(run_id, event_type, payload)
            if n > 0:
                logger.debug(f"webhook bridge: {event_type} → {n} subscriber(s) for run={run_id}")
        except Exception as exc:
            logger.debug(f"webhook bridge dispatch error (non-critical): {exc}")

    event_bus.add_post_publish_hook(_on_event_published)
    _webhook_bridge_registered = True
    logger.info("webhook bridge registered: event_bus → webhook dispatcher")
