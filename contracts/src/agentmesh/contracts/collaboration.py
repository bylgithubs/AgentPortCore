from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class CollaborationPort(Protocol):
    async def propose(self, proposals: list[dict]) -> None: ...

    async def debate(self) -> None: ...

    async def vote(self, votes: dict[str, float]) -> float: ...

    def has_consensus(self) -> bool: ...