from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agenthexcore.engine.infrastructure.knowledge.chunking.registry import get_chunker
from agenthexcore.engine.infrastructure.knowledge.parsers.registry import ParserRegistry
from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from agenthexcore.engine.domain.ports.chunker import TextChunk


@dataclass
class IngestResult:
    file_id: str = ""
    chunks_written: int = 0
    file_status: str = "pending"
    error: str | None = None
    token_count: int = 0
    extra_metadata: dict[str, Any] = field(default_factory=dict)


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    try:
        import tiktoken
        from agenthexcore.engine.config.settings import get_settings

        enc = tiktoken.encoding_for_model(get_settings().knowledge_default_embedding_model)
        return len(enc.encode(text))
    except Exception:
        return max(1, len(text) // 4)


class FileIngestor:
    def __init__(self) -> None:
        self._parser_registry = ParserRegistry.get()

    async def ingest(
        self,
        *,
        kb_id: str,
        uid: str,
        file_path: str,
        file_name: str | None = None,
        chunking_strategy: str | None = None,
        chunk_config: dict[str, Any] | None = None,
        extra_metadata: dict[str, Any] | None = None,
        parent_id: str | None = None,
        progress_callback: Callable[[int], Awaitable[Any]] | None = None,
    ) -> IngestResult:
        result = IngestResult(file_status="pending")

        parser = self._parser_registry.get_by_file(file_path)
        if not parser:
            result.file_status = "failed"
            result.error = f"No parser registered for extension in: {file_path}"
            logger.error(result.error)
            return result

        if progress_callback:
            await progress_callback(10)
        text = await parser.parse(file_path)
        if not text.strip():
            result.file_status = "failed"
            result.error = f"Empty or unparseable file: {file_path}"
            logger.error(result.error)
            return result

        if progress_callback:
            await progress_callback(25)
        chunker = get_chunker(chunking_strategy)
        text_chunks: list[TextChunk] = await chunker.chunk(text, config=chunk_config)
        if not text_chunks:
            result.file_status = "failed"
            result.error = "Chunking produced zero chunks"
            logger.error(result.error)
            return result

        total_tokens = sum(_estimate_tokens(c.content) for c in text_chunks)
        result.token_count = total_tokens

        if progress_callback:
            await progress_callback(40)

        try:
            from agenthexcore.engine.infrastructure.knowledge.adapter import (
                get_knowledge_base_adapter,
            )

            kb_adapter = get_knowledge_base_adapter()

            kf = await kb_adapter.add_file(
                kb_id=kb_id,
                file_path=file_path,
                uid=uid,
                parent_id=parent_id,
                token_count=total_tokens,
            )
            file_id = kf.id
            result.file_id = file_id

            from agenthexcore.engine.domain.ports.knowledge_base import ChunkInput

            chunk_inputs = [
                ChunkInput(
                    content=c.content,
                    chunk_index=c.chunk_index,
                    metadata={
                        **c.metadata,
                        "file_id": file_id,
                        "file_name": file_name or file_path.split("/")[-1],
                        "token_count": _estimate_tokens(c.content),
                        **(extra_metadata or {}),
                    },
                )
                for c in text_chunks
            ]

            if progress_callback:
                await progress_callback(60)

            written_chunk_ids = await kb_adapter.add_chunks(kb_id=kb_id, chunks=chunk_inputs, uid=uid)
            result.chunks_written = len(written_chunk_ids)
            result.file_status = "indexed"
            result.extra_metadata = {
                "parser": parser.__class__.__name__,
                "chunker": chunker.__class__.__name__,
                "total_tokens": total_tokens,
            }

            if progress_callback:
                await progress_callback(100)

            try:
                await kb_adapter.snapshot_file_version(
                    kb_id=kb_id,
                    file_id=file_id,
                    uid=uid,
                )
            except Exception as exc:
                logger.debug(f"Auto snapshot after ingest skipped for {file_id}: {exc}")

            logger.info(
                f"Ingested {file_name or file_path}: {result.chunks_written} chunks "
                f"({total_tokens} tokens) into KB {kb_id} via "
                f"{parser.__class__.__name__} + {chunker.__class__.__name__}"
            )

        except Exception as exc:
            result.file_status = "failed"
            result.error = str(exc)
            logger.error(f"Ingest failed for {file_path}: {exc}")

        return result
