from __future__ import annotations

from typing import Any

from agentmesh.engine.domain.ports.chunker import ChunkerPort, TextChunk


class SeparatorChunker(ChunkerPort):
    def __init__(self) -> None:
        self._default_config = {
            "separator": "\n\n",
            "max_chunk_size": 1500,
            "min_chunk_size": 50,
        }

    async def chunk(
        self, text: str, *, config: dict[str, Any] | None = None
    ) -> list[TextChunk]:
        cfg = {**self._default_config, **(config or {})}
        separator = cfg.get("separator", "\n\n")
        max_size = int(cfg.get("max_chunk_size", 1500))
        min_size = int(cfg.get("min_chunk_size", 50))

        raw_parts = text.split(separator)
        chunks: list[str] = []
        current: list[str] = []
        current_len = 0

        for part in raw_parts:
            part = part.strip()
            if not part:
                continue
            if current_len + len(part) > max_size and current:
                chunks.append(separator.join(current))
                current = [part]
                current_len = len(part)
            else:
                current.append(part)
                current_len += len(part) + len(separator)

        if current:
            chunks.append(separator.join(current))

        return [
            TextChunk(content=c, chunk_index=i, metadata={"strategy": "separator", "separator": separator})
            for i, c in enumerate(chunks)
            if len(c.strip()) >= min_size
        ]