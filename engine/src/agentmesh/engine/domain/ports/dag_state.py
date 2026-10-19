from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class DAGStateRepositoryPort(Protocol):
    async def persist_node_state(
        self,
        run_id: str,
        node_id: str,
        status: str,
        *,
        output_preview: str | None = None,
        error: str | None = None,
    ) -> None: ...
