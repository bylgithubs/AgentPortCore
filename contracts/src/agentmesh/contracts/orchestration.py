from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class OrchestrationPort(Protocol):
    async def build_plan(self, query: str, primary_agent: str, complexity_level: str | None = None) -> dict: ...

    async def execute_dag(self, dag_thread_id: str, plan_data: dict) -> str: ...

    async def cancel_dag(self, dag_thread_id: str, reason: str | None = None) -> None: ...

    async def get_dag_status(self, dag_thread_id: str) -> dict: ...
