from __future__ import annotations

from typing import Any

from loguru import logger

from agentmesh.engine.domain.ports.chunker import ChunkerPort, TextChunk


class SemanticChunker(ChunkerPort):
    def __init__(self, *, breakpoint_percentile_threshold: int = 95) -> None:
        self._default_config = {
            "breakpoint_percentile_threshold": breakpoint_percentile_threshold,
        }

    async def chunk(
        self, text: str, *, config: dict[str, Any] | None = None
    ) -> list[TextChunk]:
        cfg = {**self._default_config, **(config or {})}
        threshold = int(cfg.get("breakpoint_percentile_threshold", 95))

        try:
            from langchain_text_splitters.semantic_splitter import SemanticChunker
            from agentmesh.engine.infrastructure.embeddings.adapter import EmbeddingsAdapter

            adapter = EmbeddingsAdapter()

            def embed_func(texts: list[str]) -> list[list[float]]:
                import asyncio

                try:
                    loop = asyncio.get_event_loop()
                    if loop.is_running():
                        return loop.run_in_executor(None, lambda: asyncio.run(adapter.embed(texts)))
                except Exception:
                    pass
                return asyncio.run(adapter.embed(texts))

            splitter = SemanticChunker(
                embed_func,
                breakpoint_percentile_threshold=threshold,
            )
            raw_chunks = splitter.split_text(text)
        except ImportError as exc:
            logger.warning(f"SemanticChunker deps missing ({exc}); fallback to recursive")
            fallback = await _fallback_recursive(text, cfg)
            return fallback
        except Exception as exc:
            logger.warning(f"SemanticChunker failed ({exc}); fallback to recursive")
            fallback = await _fallback_recursive(text, cfg)
            return fallback

        return [
            TextChunk(content=c, chunk_index=i, metadata={"strategy": "semantic"})
            for i, c in enumerate(raw_chunks)
            if c.strip()
        ]


async def _fallback_recursive(text: str, cfg: dict[str, Any]) -> list[TextChunk]:
    from agentmesh.engine.infrastructure.knowledge.chunking.recursive import RecursiveChunker

    return await RecursiveChunker().chunk(text, config=cfg)