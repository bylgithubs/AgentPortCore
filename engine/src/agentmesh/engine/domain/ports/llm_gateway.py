from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@runtime_checkable
class LLMGatewayPort(Protocol):
    async def chat(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        stream: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> Any: ...

    async def stream(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AsyncIterator[Any]: ...

    async def invoke_text(
        self,
        prompt: str,
        *,
        model: str | None = None,
        temperature: float = 0.7,
    ) -> str: ...

    async def health_check(self) -> dict[str, Any]: ...

    @property
    def provider_name(self) -> str: ...
