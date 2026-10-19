from __future__ import annotations

from typing import Any

from loguru import logger

from agentmesh.engine.domain.ports.chunker import ChunkerPort, TextChunk


class ParentChildChunker(ChunkerPort):
    def __init__(self) -> None:
        self._default_config = {
            "parent_chunk_size": 1000,
            "child_chunk_size": 250,
            "child_chunk_overlap": 50,
            "parent_separators": ["\n\n", "\n", ""],
        }

    async def chunk(
        self, text: str, *, config: dict[str, Any] | None = None
    ) -> list[TextChunk]:
        cfg = {**self._default_config, **(config or {})}
        parent_size = int(cfg.get("parent_chunk_size", 1000))
        child_size = int(cfg.get("child_chunk_size", 250))
        child_overlap = int(cfg.get("child_chunk_overlap", 50))

        parents = await self._split_parents(text, parent_size, cfg.get("parent_separators"))

        all_chunks: list[TextChunk] = []
        for p_idx, parent_text in enumerate(parents):
            children = await self._split_children(parent_text, child_size, child_overlap)
            for c_idx, child_text in enumerate(children):
                all_chunks.append(
                    TextChunk(
                        content=child_text,
                        chunk_index=len(all_chunks),
                        metadata={
                            "strategy": "parent_child",
                            "is_parent": False,
                            "parent_index": p_idx,
                            "child_index_in_parent": c_idx,
                            "parent_text": parent_text,
                            "total_children_in_parent": len(children),
                        },
                    )
                )

        logger.info(
            f"ParentChildChunker: {len(parents)} parents -> {len(all_chunks)} children "
            f"(parent_size={parent_size}, child_size={child_size})"
        )
        return all_chunks

    async def _split_parents(self, text: str, parent_size: int, separators: list[str] | None) -> list[str]:
        try:
            from langchain_text_splitters import RecursiveCharacterTextSplitter

            splitter = RecursiveCharacterTextSplitter(
                chunk_size=parent_size,
                chunk_overlap=0,
                separators=separators or ["\n\n", "\n", ""],
            )
            raw = splitter.split_text(text)
        except ImportError:
            raw = self._fallback_split(text, parent_size, 0)
        return [c for c in raw if c.strip()]

    async def _split_children(self, text: str, child_size: int, overlap: int) -> list[str]:
        try:
            from langchain_text_splitters import RecursiveCharacterTextSplitter

            splitter = RecursiveCharacterTextSplitter(
                chunk_size=child_size,
                chunk_overlap=overlap,
            )
            raw = splitter.split_text(text)
        except ImportError:
            raw = self._fallback_split(text, child_size, overlap)
        return [c for c in raw if c.strip()]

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