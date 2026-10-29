from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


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
        agent_slug: str | None = None,
        message: str | list[dict[str, Any]],
        thread_id: str | None = None,
        instance_id: str | None = None,
        agent_context: dict[str, Any] | None = None,
        project_id: int | None = None,
    ) -> RunResult: ...

    async def get_run(self, run_id: str) -> RunResult | None: ...
