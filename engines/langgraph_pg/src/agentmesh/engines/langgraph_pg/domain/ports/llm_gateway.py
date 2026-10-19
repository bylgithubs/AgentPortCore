from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@runtime_checkable
class LLMGatewayPort(Protocol):
    """LLM 多 provider 网关抽象。"""

    async def chat(self, messages: list[dict[str, Any]], model: str | None = None) -> dict[str, Any]: ...

    def stream(self, messages: list[dict[str, Any]], model: str | None = None) -> AsyncIterator[dict[str, Any]]: ...
