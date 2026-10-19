from __future__ import annotations

from dataclasses import dataclass, field
from typing import AsyncIterator

from loguru import logger


@dataclass
class EngineEndpoint:
    engine_id: str
    base_url: str
    weight: float = 1.0
    healthy: bool = True
    concurrency: int = 0


class FederationRouter:
    def __init__(self):
        self._endpoints: dict[str, EngineEndpoint] = {}

    def register(self, endpoint: EngineEndpoint) -> None:
        self._endpoints[endpoint.engine_id] = endpoint
        logger.info(f"FederationRouter registered engine={endpoint.engine_id} at {endpoint.base_url}")

    def unregister(self, engine_id: str) -> None:
        self._endpoints.pop(engine_id, None)

    def list_healthy(self) -> list[EngineEndpoint]:
        return [e for e in self._endpoints.values() if e.healthy]

    def route_node(self, node_id: str, agent_slug: str) -> EngineEndpoint | None:
        healthy = self.list_healthy()
        if not healthy:
            return None
        chosen = min(healthy, key=lambda e: e.concurrency / max(e.weight, 0.01))
        chosen.concurrency += 1
        return chosen

    def release(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].concurrency = max(
                0, self._endpoints[engine_id].concurrency - 1
            )

    def mark_unhealthy(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].healthy = False

    def mark_healthy(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].healthy = True