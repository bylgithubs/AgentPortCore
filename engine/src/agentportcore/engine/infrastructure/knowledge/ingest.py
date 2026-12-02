from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.infrastructure.knowledge.chunking.registry import get_chunker
from agentportcore.engine.infrastructure.knowledge.parsers.registry import ParserRegistry
from agentportcore.engine.infrastructure.object_store.uri import parse_object_store_uri
from agentportcore.engine.infrastructure.observability.otel_tracer import traced
from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from agentportcore.engine.domain.ports.chunker import TextChunk


@dataclass
class IngestResult:
    file_id: str = ""
    chunks_written: int = 0
    file_status: str = "pending"
    error: str | None = None
    token_count: int = 0
    file_size: int = 0
    content_hash: str | None = None
    thumbnail_url: str | None = None
    extra_metadata: dict[str, Any] = field(default_factory=dict)


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    try:
        import tiktoken
        from agentportcore.engine.config.settings import get_settings

        enc = tiktoken.encoding_for_model(get_settings().knowledge_default_embedding_model)
        return len(enc.encode(text))
    except Exception:
        return max(1, len(text) // 4)


class FileIngestor:
    _CONTENT_TYPE_MAP: dict[str, str] = {
            ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
            ".webp": "image", ".bmp": "image", ".tiff": "image", ".tif": "image",
            ".heic": "image", ".svg": "image",
            ".mp3": "audio", ".wav": "audio", ".m4a": "audio", ".flac": "audio",
            ".ogg": "audio", ".aac": "audio", ".webm": "audio", ".opus": "audio",
            ".mp4": "video", ".mov": "video", ".avi": "video", ".mkv": "video",
            ".m4v": "video", ".flv": "video", ".wmv": "video",
            ".pdf": "document", ".docx": "document", ".doc": "document",
            ".pptx": "document", ".ppt": "document",
            ".xlsx": "document", ".xls": "document", ".csv": "document",
            ".epub": "document",
            ".json": "document", ".jsonl": "document",
            ".html": "document", ".htm": "document",
            ".md": "document", ".markdown": "document",
            ".txt": "text", ".log": "text",
            ".py": "text", ".js": "text", ".ts": "text", ".go": "text",
            ".java": "text", ".sql": "text", ".xml": "text",
            ".yaml": "text", ".yml": "text",
        }

    def __init__(self) -> None:
        self._parser_registry = ParserRegistry.get()

    @classmethod
    def _detect_content_type(cls, path: str) -> str:
        ext = os.path.splitext(path)[1].lower()
        return cls._CONTENT_TYPE_MAP.get(ext, "text")

    @classmethod
    def _guess_mime(cls, path: str) -> str | None:
        import mimetypes

        mime, _ = mimetypes.guess_type(path)
        return mime

    @traced("ingest._gen_thumb")
    async def _maybe_generate_thumbnail(
        self, local_path: str, kb_id: str, content_type: str
    ) -> str | None:
        if content_type not in ("image", "video"):
            return None
        try:
            from agentportcore.engine.infrastructure.multimodal.image_processor import ImageProcessor
            from agentportcore.engine.infrastructure.object_store.factory import get_object_store

            ip = ImageProcessor(thumbnail_size=(256, 256))
            with open(local_path, "rb") as f:
                raw = f.read()

            if content_type == "image":
                thumb = ip.thumbnail(raw, filename_hint=os.path.basename(local_path))
                data = thumb.data
            else:
                try:
                    import cv2
                    import numpy

                    cap = cv2.VideoCapture(local_path)
                    ok, frame = cap.read()
                    cap.release()
                    if not ok:
                        return None
                    _, buf = cv2.imencode(".png", frame)
                    data = ip.thumbnail(buf.tobytes(), filename_hint="frame.png").data
                except ImportError:
                    logger.debug("opencv not available, skip video thumbnail")
                    return None

            store = get_object_store()
            key = f"kb/{kb_id}/thumbs/{os.path.splitext(os.path.basename(local_path))[0]}.thumb.png"
            return await store.put(key, data)
        except Exception as exc:
            logger.debug(f"thumbnail generation skipped: {exc}")
            return None

    @traced("ingest._resolve_local")
    async def _resolve_to_local(
        self,
        source_path: str,
        *,
        kb_id: str | None = None,
    ) -> tuple[str, int, str | None]:
        parsed = parse_object_store_uri(source_path)
        if parsed is None:
            if os.path.isfile(source_path):
                size = os.path.getsize(source_path)
                h = hashlib.sha256()
                with open(source_path, "rb") as f:
                    for chunk in iter(lambda: f.read(65536), b""):
                        h.update(chunk)
                return source_path, size, h.hexdigest()
            return source_path, 0, None

        scheme, rest = parsed
        if scheme == "file":
            real_path = rest
            if os.path.isfile(real_path):
                size = os.path.getsize(real_path)
                h = hashlib.sha256()
                with open(real_path, "rb") as f:
                    for chunk in iter(lambda: f.read(65536), b""):
                        h.update(chunk)
                return real_path, size, h.hexdigest()
            return real_path, 0, None

        from agentportcore.engine.infrastructure.object_store.factory import get_object_store

        store = get_object_store()
        suffix = os.path.splitext(rest)[1] or ""
        import uuid as _uuid

        base_dir = os.path.join(tempfile.gettempdir(), "agentportcore-ingest")
        if kb_id:
            base_dir = os.path.join(base_dir, kb_id)
        os.makedirs(base_dir, exist_ok=True)
        tmp_path = os.path.join(base_dir, f"{_uuid.uuid4().hex}{suffix}")

        if hasattr(store, "download_to_file"):
            ok = await store.download_to_file(rest, tmp_path)
            if not ok or not os.path.isfile(tmp_path):
                raise FileNotFoundError(f"object_store: {scheme}://{rest} not found or inaccessible")
            size = os.path.getsize(tmp_path)
            h = hashlib.sha256()
            with open(tmp_path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            return tmp_path, size, h.hexdigest()

        data = await store.get(rest)
        if data is None:
            raise FileNotFoundError(f"object_store: {scheme}://{rest} not found or inaccessible")
        with open(tmp_path, "wb") as tmp:
            tmp.write(data)
        content_hash = hashlib.sha256(data).hexdigest()
        return tmp_path, len(data), content_hash

    @traced("ingest.ingest", attr_keys=("kb_id", "file_path",))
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
        per_chunk_callback: Callable[[int], Awaitable[Any]] | None = None,
    ) -> IngestResult:
        from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

        span = tracer.start_span(
            "ingest.file",
            attributes={
                "kb_id": kb_id,
                "uid": uid,
                "chunking_strategy": chunking_strategy or "default",
            },
        )
        result = IngestResult(file_status="pending")
        local_path: str | None = None
        file_id_created: str | None = None

        async def _create_file_record(ct: str | None = None, mime: str | None = None) -> str | None:
            nonlocal file_id_created
            if file_id_created is not None:
                return file_id_created
            try:
                kb_adapter = get_knowledge_base_adapter()
                kf = await kb_adapter.add_file(
                    kb_id=kb_id,
                    file_path=file_path,
                    uid=uid,
                    filename=file_name,
                    content_type=ct,
                    mime_type=mime,
                    parent_id=parent_id,
                    token_count=0,
                    file_size=result.file_size or None,
                    content_hash=result.content_hash,
                )
                file_id_created = kf.id
                result.file_id = kf.id
                span.set_attribute("file_id", kf.id)
                return kf.id
            except Exception as exc:
                logger.error(f"Failed to create file record for {file_path}: {exc}")
                return None

        async def _update_file_status(status: str, error_msg: str | None = None) -> None:
            if not file_id_created:
                return
            try:
                from agentportcore.engine.infrastructure.postgres.database import db_manager
                from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile

                async with db_manager.session(uid=uid) as db:
                    row = await db.get(KnowledgeFile, file_id_created)
                    if row is None:
                        return
                    row.status = status
                    if error_msg is not None:
                        row.error_message = error_msg
                    await db.flush()
            except Exception as exc:
                logger.debug(f"failed to update file {file_id_created} status to {status}: {exc}")

        try:
            local_path, resolved_size, resolved_hash = await self._resolve_to_local(file_path, kb_id=kb_id)
            result.file_size = resolved_size
            result.content_hash = resolved_hash
            span.set_attribute("file_size", resolved_size)

            detected_ct = self._detect_content_type(local_path)
            detected_mime = self._guess_mime(local_path)

            parser = self._parser_registry.get_by_file(local_path)
            if not parser:
                result.file_status = "failed"
                result.error = f"No parser registered for extension in: {local_path}"
                logger.error(result.error)
                await _create_file_record(ct=detected_ct, mime=detected_mime)
                await _update_file_status("error", result.error)
                self._cleanup_temp(local_path, file_path)
                return result

            file_id = await _create_file_record(ct=detected_ct, mime=detected_mime)

            try:
                text = await parser.parse(local_path)
            except Exception as exc:
                result.file_status = "failed"
                result.error = f"Parser error: {exc}"
                logger.error(result.error)
                await _update_file_status("error", result.error)
                self._cleanup_temp(local_path, file_path)
                return result

            if not text.strip():
                result.file_status = "failed"
                result.error = f"Empty or unparseable file: {file_path}"
                logger.error(result.error)
                await _update_file_status("error", result.error)
                self._cleanup_temp(local_path, file_path)
                return result

            span.set_attribute("content_type", detected_ct)

            try:
                result.thumbnail_url = await self._maybe_generate_thumbnail(local_path, kb_id, detected_ct)
            except Exception:
                result.thumbnail_url = None

            if progress_callback:
                await progress_callback(25)
            chunker = get_chunker(chunking_strategy)
            text_chunks: list[TextChunk] = await chunker.chunk(text, config=chunk_config)
            if not text_chunks:
                result.file_status = "failed"
                result.error = "Chunking produced zero chunks"
                logger.error(result.error)
                await _update_file_status("error", result.error)
                self._cleanup_temp(local_path, file_path)
                return result

            try:
                from agentportcore.engine.config.settings import get_settings

                _s = get_settings()
                _dedup_enabled = getattr(_s, "knowledge_auto_dedup_enabled", True)
                _semantic_threshold = getattr(_s, "knowledge_auto_dedup_threshold", 0.95)
                if _dedup_enabled:
                    from agentportcore.engine.infrastructure.knowledge.dedup import dedup_pipeline

                    _dedup = await dedup_pipeline(
                        text_chunks,
                        kb_id=kb_id,
                        uid=uid,
                        semantic_threshold=_semantic_threshold,
                        enable_semantic=True,
                    )
                    if _dedup.exact_removed > 0 or _dedup.semantic_removed > 0:
                        logger.info(
                            f"dedup: {_dedup.total_input} -> {_dedup.kept} "
                            f"(exact={_dedup.exact_removed}, semantic={_dedup.semantic_removed})"
                        )
                        text_chunks = text_chunks[: _dedup.kept]
            except Exception as exc:
                logger.debug(f"dedup pipeline skipped: {exc}")

            if not text_chunks:
                result.file_status = "skipped"
                result.error = None
                skip_reason = "All chunks deduplicated against existing knowledge base content"
                logger.info(skip_reason)
                await _update_file_status("skipped", skip_reason)
                self._cleanup_temp(local_path, file_path)
                return result

            total_tokens = sum(_estimate_tokens(c.content) for c in text_chunks)
            result.token_count = total_tokens
            span.set_attribute("chunk_count", len(text_chunks))
            span.set_attribute("token_count", total_tokens)

            if progress_callback:
                await progress_callback(40)

            file_id = file_id_created
            kb_adapter = get_knowledge_base_adapter()

            try:
                from agentportcore.engine.domain.ports.knowledge_base import ChunkInput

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

                written_chunk_ids = await kb_adapter.add_chunks(kb_id=kb_id, chunks=chunk_inputs, uid=uid, per_chunk_callback=per_chunk_callback)
                result.chunks_written = len(written_chunk_ids)
                result.file_status = "indexed"
                result.extra_metadata = {
                    "parser": parser.__class__.__name__,
                    "chunker": chunker.__class__.__name__,
                    "total_tokens": total_tokens,
                }
                span.set_attribute("file_id", file_id)
                span.set_attribute("chunks_written", result.chunks_written)

                try:
                    from agentportcore.engine.config.settings import get_settings

                    _s = get_settings()
                    _kg_enabled = getattr(_s, "knowledge_graph_enabled", True)
                    if _kg_enabled:
                        from agentportcore.engine.infrastructure.knowledge.graph.service import (
                            extract_and_persist_graph_for_file,
                        )

                        _kg_result = await extract_and_persist_graph_for_file(
                            kb_id=kb_id,
                            uid=uid,
                            file_id=file_id,
                            file_name=file_name or file_path.split("/")[-1],
                            chunks=text_chunks,
                            enabled=True,
                        )
                        if _kg_result.get("entities", 0) > 0:
                            result.extra_metadata["graph_entities"] = _kg_result["entities"]
                            result.extra_metadata["graph_relations"] = _kg_result.get("relations", 0)
                except Exception as exc:
                    logger.debug(f"graph extraction skipped for {file_id}: {exc}")

                try:
                    quality = await _assess_file_quality(text_chunks, total_tokens)
                    result.extra_metadata["quality"] = quality
                    if quality["warnings"]:
                        logger.warning(
                            f"Ingest quality warnings for {file_id}: {quality['warnings']} "
                            f"(score={quality['quality_score']})"
                        )
                except Exception as exc:
                    logger.debug(f"quality assessment skipped for {file_id}: {exc}")

                if detected_mime and (detected_mime.startswith("image/") or detected_mime.startswith("audio/")):
                    try:
                        mm_result = await _run_multimodal_enrichment(
                            detected_mime=detected_mime,
                            local_path=local_path or file_path,
                            kb_id=kb_id,
                            uid=uid,
                            file_id=file_id,
                            file_name=file_name or file_path.split("/")[-1],
                        )
                        if mm_result.get("enriched"):
                            result.extra_metadata["multimodal"] = {
                                k: v for k, v in mm_result.items() if k != "enriched"
                            }

                            from agentportcore.engine.config.settings import get_settings as _gs

                            _s = _gs()
                            if getattr(_s, "knowledge_multimodal_enrich_to_chunks", True):
                                mm_texts: list[tuple[str, str]] = []
                                if mm_result.get("ocr_text"):
                                    mm_texts.append(("ocr", mm_result["ocr_text"]))
                                if mm_result.get("vision_summary"):
                                    mm_texts.append(("vision", mm_result["vision_summary"]))
                                if mm_result.get("audio_transcript"):
                                    mm_texts.append(("asr", mm_result["audio_transcript"]))

                                if mm_texts:
                                    from agentportcore.engine.domain.ports.knowledge_base import ChunkInput

                                    mm_extra_chunks = [
                                        ChunkInput(
                                            content=text,
                                            chunk_index=len(text_chunks) + idx,
                                            metadata={
                                                **(extra_metadata or {}),
                                                "file_id": file_id,
                                                "file_name": file_name or file_path.split("/")[-1],
                                                "source": "multimodal_enrichment",
                                                "mm_type": mm_type,
                                                "token_count": _estimate_tokens(text),
                                            },
                                        )
                                        for idx, (mm_type, text) in enumerate(mm_texts)
                                    ]
                                    mm_written = await kb_adapter.add_chunks(
                                        kb_id=kb_id,
                                        chunks=mm_extra_chunks,
                                        uid=uid,
                                        per_chunk_callback=per_chunk_callback,
                                    )
                                    result.chunks_written = (result.chunks_written or 0) + len(mm_written)
                                    result.extra_metadata["multimodal"]["chunks_added"] = len(mm_written)
                    except Exception as exc:
                        logger.debug(f"multimodal enrichment skipped for {file_id}: {exc}")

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

                await _update_file_status("indexed")

            except Exception as exc:
                result.file_status = "failed"
                result.error = str(exc)
                logger.error(f"Ingest failed for {file_path}: {exc}")
                await _update_file_status("error", result.error)
        except Exception as exc:
            span.record_exception(exc)
            raise
        finally:
            span.set_attribute("file_status", result.file_status)
            tracer.end_span(span)
            if local_path is not None:
                self._cleanup_temp(local_path, file_path)

        return result

    @staticmethod
    def _cleanup_temp(local_path: str, original_path: str) -> None:
        if local_path == original_path:
            return
        parsed = parse_object_store_uri(original_path)
        if parsed is None:
            return
        with contextlib.suppress(Exception):
            os.unlink(local_path)

async def _assess_file_quality(
    text_chunks: list[Any],
    total_tokens: int,
) -> dict[str, Any]:
    chunk_count = len(text_chunks)
    if chunk_count == 0:
        return {"quality_score": 0.0, "warnings": ["no_chunks"], "chunk_count": 0}

    empty_chunks = 0
    short_chunks = 0
    total_chars = 0
    contents: list[str] = []
    for c in text_chunks:
        content = getattr(c, "content", str(c))
        content = content.strip()
        contents.append(content)
        if not content:
            empty_chunks += 1
            continue
        clen = len(content)
        total_chars += clen
        if clen < 20:
            short_chunks += 1

    avg_chars = total_chars / max(1, chunk_count - empty_chunks)

    empty_ratio = empty_chunks / chunk_count
    short_ratio = short_chunks / chunk_count if chunk_count > 0 else 0
    dup_ratio = 0.0
    try:
        seen: set[str] = set()
        for txt in contents:
            key = txt[:80].lower()
            if key in seen:
                dup_ratio += 1
            seen.add(key)
        dup_ratio = dup_ratio / chunk_count if chunk_count > 0 else 0
    except Exception:
        pass

    warnings: list[str] = []
    if empty_ratio > 0.3:
        warnings.append(f"high_empty_ratio:{empty_ratio:.2f}")
    if short_ratio > 0.4:
        warnings.append(f"many_short_chunks:{short_ratio:.2f}")
    if dup_ratio > 0.2:
        warnings.append(f"high_duplication:{dup_ratio:.2f}")
    if avg_chars < 50:
        warnings.append(f"very_short_avg:{avg_chars:.0f}")

    quality_score = 1.0 - (empty_ratio * 0.4 + short_ratio * 0.25 + dup_ratio * 0.25)
    quality_score = max(0.0, min(1.0, quality_score))

    return {
        "quality_score": round(quality_score, 3),
        "chunk_count": chunk_count,
        "avg_chars_per_chunk": round(avg_chars, 1),
        "empty_ratio": round(empty_ratio, 3),
        "short_ratio": round(short_ratio, 3),
        "duplication_ratio": round(dup_ratio, 3),
        "total_tokens": total_tokens,
        "warnings": warnings,
    }


async def _run_multimodal_enrichment(
    *,
    detected_mime: str,
    local_path: str,
    kb_id: str,
    uid: str,
    file_id: str,
    file_name: str,
) -> dict[str, Any]:
    import base64
    import mimetypes
    from pathlib import Path

    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    enabled = getattr(s, "knowledge_multimodal_auto_enrich", True)
    if not enabled:
        return {"enriched": False}

    mime = detected_mime.lower()
    result: dict[str, Any] = {"enriched": False, "mime": mime}

    data_url = None
    try:
        p = Path(local_path)
        if p.exists():
            raw = p.read_bytes()
            guess_mime = mime or (mimetypes.guess_type(str(p))[0] or "application/octet-stream")
            b64 = base64.b64encode(raw).decode("utf-8")
            data_url = f"data:{guess_mime};base64,{b64}"
    except Exception:
        data_url = None

    if data_url is None:
        return result

    try:
        from agentportcore.engine.infrastructure.multimodal.provider import (
            get_multimodal_provider,
        )

        provider = get_multimodal_provider()
    except Exception as exc:
        logger.debug(f"multimodal provider unavailable for {file_id}: {exc}")
        return result

    if mime.startswith("image/"):
        try:
            ocr = await provider.ocr(data_url)
            if ocr and len(ocr.strip()) > 20:
                result["enriched"] = True
                result["ocr_text"] = ocr.strip()
            vision = await provider.vision_analyze(data_url, "Describe this image in detail")
            if vision and len(vision.strip()) > 10:
                result["vision_summary"] = vision.strip()
        except Exception as exc:
            logger.debug(f"multimodal image enrichment failed for {file_id}: {exc}")

    elif mime.startswith("audio/"):
        try:
            transcript = await provider.transcribe(data_url)
            if transcript and len(transcript.strip()) > 5:
                result["enriched"] = True
                result["audio_transcript"] = transcript.strip()
        except Exception as exc:
            logger.debug(f"multimodal audio enrichment failed for {file_id}: {exc}")

    return result
