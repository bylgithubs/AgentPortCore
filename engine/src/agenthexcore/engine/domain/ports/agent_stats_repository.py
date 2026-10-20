from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class AgentStatsRepositoryPort(Protocol):
    async def upsert(
        self,
        agent_id: str,
        *,
        success: bool,
        latency_ms: int,
        tokens: int,
    ) -> None: ...

    async def load_all(self) -> dict[str, dict]: ...
