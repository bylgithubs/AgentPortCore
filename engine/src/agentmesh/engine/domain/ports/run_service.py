from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass
class RunResult:
    run_id: str
    status: str
    output_preview: str = ""
    error_message: str | None = None


@runtime_checkable
class RunServicePort(Protocol):
    async def create_chat_run(
        self,
        *,
        uid: str,
        agent_slug: str,
        message: str,
        thread_id: str | None = None,
    ) -> RunResult: ...

    async def get_run(self, run_id: str) -> RunResult | None: ...
