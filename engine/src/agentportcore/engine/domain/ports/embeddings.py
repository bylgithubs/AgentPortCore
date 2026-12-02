from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class EmbeddingsPort(Protocol):
    async def embed(
        self,
        texts: list[str],
        *,
        model: str = "text-embedding-3-small",
    ) -> list[list[float]]: ...

    def embed_query(
        self,
        text: str,
        *,
        model: str | None = None,
    ) -> list[float]: ...
