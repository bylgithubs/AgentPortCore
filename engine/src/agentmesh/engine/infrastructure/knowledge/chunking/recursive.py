from __future__ import annotations

from typing import Any

from loguru import logger

from agentmesh.engine.domain.ports.chunker import ChunkerPort, TextChunk


class RecursiveChunker(ChunkerPort):
    def __init__(self) -> None:
        self._default_config = {
            "chunk_size": 1000,
            "chunk_overlap": 200,
            "separators": ["\n\n", "\n", " ", ""],
        }

    async def chunk(
        self, text: str, *, config: dict[str, Any] | None = None
    ) -> list[TextChunk]:
        cfg = {**self._default_config, **(config or {})}
        chunk_size = int(cfg.get("chunk_size", 1000))
        chunk_overlap = int(cfg.get("chunk_overlap", 200))

        try:
            from langchain_text_splitters import RecursiveCharacterTextSplitter

            splitter = RecursiveCharacterTextSplitter(
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                separators=cfg.get("separators"),
            )
            raw_chunks = splitter.split_text(text)
        except ImportError:
            logger.warning("langchain-text-splitters not installed; using fallback recursive split")
            raw_chunks = self._fallback_split(text, chunk_size, chunk_overlap)

        return [
            TextChunk(content=c, chunk_index=i, metadata={"strategy": "recursive"})
            for i, c in enumerate(raw_chunks)
            if c.strip()
        ]

    @staticmethod
    def _fallback_split(text: str, chunk_size: int, overlap: int) -> list[str]:
        if not text.strip():
            return []
        chunks: list[str] = []
        start = 0
        while start < len(text):
            end = min(start + chunk_size, len(text))
            chunks.append(text[start:end])
            if end >= len(text):
                break
            start = end - overlap
        return chunks