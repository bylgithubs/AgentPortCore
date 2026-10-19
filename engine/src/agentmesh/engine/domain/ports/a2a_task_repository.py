from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class A2ATaskRepositoryPort(Protocol):
    async def save(
        self,
        task_id: str,
        status: str,
        *,
        agent_name: str | None = None,
        input_data: dict | None = None,
        output_data: dict | None = None,
        metadata: dict | None = None,
        history: list | None = None,
        run_id: str | None = None,
    ) -> None: ...

    async def get(self, task_id: str) -> dict | None: ...

    async def find_unfinished(self, terminal_statuses: list[str]) -> list[dict]: ...
