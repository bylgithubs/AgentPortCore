from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class AgentRegistryPort(Protocol):
    """Agent 注册与发现抽象。"""

    async def register(self, manifest: dict[str, Any]) -> dict[str, Any]: ...

    async def get(self, agent_slug: str) -> dict[str, Any] | None: ...

    async def list(self, limit: int = 100) -> list[dict[str, Any]]: ...
