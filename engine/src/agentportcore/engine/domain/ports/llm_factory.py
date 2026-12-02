from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LLMFactoryPort(Protocol):
    def create_llm(
        self,
        model: str | None = None,
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
    ) -> Any: ...
