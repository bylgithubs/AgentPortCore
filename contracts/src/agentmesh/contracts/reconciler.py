from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class ReconcilerPort(Protocol):
    async def run(self) -> dict: ...
