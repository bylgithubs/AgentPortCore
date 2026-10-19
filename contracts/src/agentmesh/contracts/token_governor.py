from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class TokenGovernorPort(Protocol):
    async def check_and_consume(self, run_id: str, category: str, estimated_tokens: int) -> tuple[bool, int]: ...

    async def create_budget(
        self, run_id: str, total: int | None = None, category_ratios: dict[str, float] | None = None
    ) -> None: ...

    async def release(self, run_id: str) -> None: ...
