from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class TextChunk:
    content: str
    chunk_index: int
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class ChunkerPort(Protocol):
    async def chunk(
        self, text: str, *, config: dict[str, Any] | None = None
    ) -> list[TextChunk]: ...