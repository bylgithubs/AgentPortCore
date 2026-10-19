from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class MetricsPort(Protocol):
    def start_run(self, run_id: str) -> None: ...
    def observe(self, name: str, value: float, *, labels: dict[str, str] | None = None) -> None: ...
    def incr(self, name: str, *, labels: dict[str, str] | None = None) -> None: ...


@runtime_checkable
class StepTracerPort(Protocol):
    async def create_step(
        self,
        run_id: str,
        step_type: str,
        *,
        agent_id: str | None = None,
        input_data: dict | None = None,
    ) -> str: ...

    async def complete_step(
        self,
        step_id: str,
        *,
        status: str = "completed",
        output_data: dict | None = None,
        error_message: str | None = None,
    ) -> None: ...
