from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from agentportcore.contracts.event import StreamEvent
    from agentportcore.contracts.run import (
        EngineHealth,
        RunRequest,
        RunResponse,
        RunSummary,
    )


@runtime_checkable
class EnginePort(Protocol):
    """Layer4 产品调用 Layer3 引擎的唯一抽象接口。"""

    async def create_run(self, request: RunRequest) -> RunResponse: ...

    async def get_run(self, run_id: str) -> RunResponse: ...

    async def cancel_run(self, run_id: str, reason: str | None = None) -> None: ...

    async def resume_run(self, run_id: str, checkpoint_id: str | None = None) -> RunResponse: ...

    async def list_runs(self, thread_id: str, limit: int = 50) -> list[RunSummary]: ...

    def stream_run(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[StreamEvent]: ...

    async def health(self) -> EngineHealth: ...
