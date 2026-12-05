from __future__ import annotations

import asyncio
import contextlib
import tempfile
from pathlib import Path
from typing import Any

from loguru import logger

from agentportcore.engine.application.deps import metrics
from agentportcore.engine.domain.ports.knowledge_base import ChunkInput, KnowledgeBaseSpec
from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter
from agentportcore.engine.infrastructure.observability.otel_tracer import traced
from agentportcore.engine.server.schemas.knowledge_schemas import (
    KnowledgeACLGrantRequest,
    KnowledgeACLResponse,
    KnowledgeBaseCreateRequest,
    KnowledgeBaseResponse,
    KnowledgeBaseUpdateRequest,
    KnowledgeChunksAddRequest,
    KnowledgeChunkUpdateRequest,
    KnowledgeFileResponse,
    KnowledgeFolderCreateRequest,
    KnowledgeSearchMultiRequest,
    KnowledgeSearchResponse,
    KnowledgeSearchSingleRequest,
    KnowledgeStatsResponse,
    SearchResultItem,
)
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def _to_result_item(r: Any) -> SearchResultItem:
    meta = r.metadata or {}
    citation_key = meta.pop("_citation", None) if isinstance(meta, dict) else None
    provenance = meta.pop("_provenance", None) if isinstance(meta, dict) else None
    return SearchResultItem(
        chunk_id=r.chunk_id,
        content=r.content,
        metadata=meta if isinstance(meta, dict) else {},
        kb_id=getattr(r, "kb_id", None),
        file_id=r.file_id,
        dense_score=r.dense_score,
        sparse_score=r.sparse_score,
        graph_score=r.graph_score,
        rrf_score=r.rrf_score,
        final_score=r.final_score,
        source=r.source,
        citation_key=citation_key,
        provenance=provenance,
    )


def _iso(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return v.isoformat()


def _kb_to_response(kb: Any) -> KnowledgeBaseResponse:
    return KnowledgeBaseResponse(
        id=kb.id,
        uid=kb.uid,
        name=kb.name,
        description=kb.description,
        project_id=kb.project_id,
        classification=getattr(kb, "classification", "internal") or "internal",
        chunk_size=kb.chunk_size,
        chunk_overlap=kb.chunk_overlap,
        chunking_strategy=kb.chunking_strategy,
        embedding_model=kb.embedding_model,
        embedding_dim=kb.embedding_dim,
        retrieval_strategy=kb.retrieval_strategy,
        reranker_enabled=kb.reranker_enabled,
        reranker_model=kb.reranker_model,
        bm25_weight=kb.bm25_weight,
        vector_weight=kb.vector_weight,
        rrf_k=kb.rrf_k,
        extra_metadata=kb.extra_metadata,
        created_at=_iso(kb.created_at),
        updated_at=_iso(kb.updated_at),
    )


def _file_to_response(f: Any) -> KnowledgeFileResponse:
    return KnowledgeFileResponse(
        id=f.id,
        kb_id=f.kb_id,
        uid=f.uid,
        filename=f.filename,
        source_path=f.source_path,
        content_type=f.content_type,
        status=f.status,
        content_hash=f.content_hash,
        file_size=f.file_size,
        chunk_count=f.chunk_count,
        token_count=f.token_count,
        error_message=f.error_message,
        parent_id=getattr(f, "parent_id", None),
        is_folder=bool(getattr(f, "is_folder", False)),
        created_at=_iso(f.created_at),
        updated_at=_iso(f.updated_at),
    )


@router.post("/kbs", response_model=KnowledgeBaseResponse)
@traced("kb_router.create_kb")
async def create_kb(req: KnowledgeBaseCreateRequest) -> KnowledgeBaseResponse:
    adapter = get_knowledge_base_adapter()
    spec = KnowledgeBaseSpec(
        name=req.name,
        description=req.description,
        project_id=req.project_id,
        classification=req.classification,
        chunk_size=req.chunk_size,
        chunk_overlap=req.chunk_overlap,
        chunking_strategy=req.chunking_strategy,
        embedding_model=req.embedding_model,
        embedding_dim=req.embedding_dim,
        retrieval_strategy=req.retrieval_strategy,
        reranker_enabled=req.reranker_enabled,
        reranker_model=req.reranker_model,
        bm25_weight=req.bm25_weight,
        vector_weight=req.vector_weight,
        rrf_k=req.rrf_k,
        extra_metadata=req.extra_metadata,
    )
    kb = await adapter.create_kb(spec, uid=req.uid)
    metrics.incr("knowledge_kb_created")
    return _kb_to_response(kb)


@router.get("/kbs", response_model=list[KnowledgeBaseResponse])
async def list_kbs(uid: str = "default-user", project_id: int | None = None) -> list[KnowledgeBaseResponse]:
    adapter = get_knowledge_base_adapter()
    kbs = await adapter.list_kbs(uid=uid, project_id=project_id)
    return [_kb_to_response(k) for k in kbs]


@router.get("/kbs/{kb_id}", response_model=KnowledgeBaseResponse)
async def get_kb(kb_id: str, uid: str = "default-user") -> KnowledgeBaseResponse:
    adapter = get_knowledge_base_adapter()
    kb = await adapter.get_kb(kb_id, uid=uid)
    if kb is None:
        raise HTTPException(status_code=404, detail="knowledge base not found")
    return _kb_to_response(kb)


@router.put("/kbs/{kb_id}", response_model=KnowledgeBaseResponse)
async def update_kb(kb_id: str, req: KnowledgeBaseUpdateRequest, uid: str = "default-user") -> KnowledgeBaseResponse:
    adapter = get_knowledge_base_adapter()
    patch = req.model_dump(exclude_unset=True)
    patch.pop("uid", None)
    try:
        kb = await adapter.update_kb(kb_id, patch, uid=uid)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    metrics.incr("knowledge_kb_updated")
    return _kb_to_response(kb)


@router.delete("/kbs/{kb_id}")
async def delete_kb(kb_id: str, uid: str = "default-user", hard: bool = False):
    adapter = get_knowledge_base_adapter()
    try:
        await adapter.delete_kb(kb_id, uid=uid, hard=hard)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    metrics.incr("knowledge_kb_deleted")
    return {"deleted": True, "kb_id": kb_id, "hard": hard}


@router.post("/kbs/{kb_id}/files", response_model=KnowledgeFileResponse)
@traced("kb_router.add_file")
async def add_file(
    kb_id: str,
    file_path: str,
    content_type: str | None = None,
    uid: str = "default-user",
) -> KnowledgeFileResponse:
    adapter = get_knowledge_base_adapter()
    from agentportcore.engine.domain.stable.services.quota_enforcer import QuotaExceededError

    try:
        f = await adapter.add_file(kb_id, file_path, uid=uid, content_type=content_type)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except QuotaExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    return _file_to_response(f)


@router.get("/kbs/{kb_id}/files", response_model=list[KnowledgeFileResponse])
async def list_files(kb_id: str, uid: str = "default-user") -> list[KnowledgeFileResponse]:
    adapter = get_knowledge_base_adapter()
    files = await adapter.list_files(kb_id, uid=uid)
    return [_file_to_response(f) for f in files]


@router.get("/kbs/{kb_id}/tree", response_model=list[KnowledgeFileResponse])
async def get_kb_tree(kb_id: str, uid: str = "default-user") -> list[KnowledgeFileResponse]:
    adapter = get_knowledge_base_adapter()
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access
    await require_kb_access(kb_id, uid, capability="read")

    flat = await adapter.list_files(kb_id, uid=uid)
    nodes = [_file_to_response(f) for f in flat]

    by_id: dict[str, KnowledgeFileResponse] = {n.id: n for n in nodes}
    roots: list[KnowledgeFileResponse] = []
    for n in nodes:
        if n.parent_id and n.parent_id in by_id:
            parent = by_id[n.parent_id]
            if parent.children is None:
                parent.children = []
            parent.children.append(n)
        else:
            roots.append(n)

    def _sort(n: KnowledgeFileResponse) -> KnowledgeFileResponse:
        if n.children:
            n.children.sort(key=lambda c: (not c.is_folder, c.filename.lower()))
            for c in n.children:
                _sort(c)
        return n

    for r in roots:
        _sort(r)
    roots.sort(key=lambda c: (not c.is_folder, c.filename.lower()))
    return roots


@router.delete("/kbs/{kb_id}/files/{file_id}")
async def delete_file(kb_id: str, file_id: str, uid: str = "default-user"):
    adapter = get_knowledge_base_adapter()
    try:
        await adapter.delete_file(kb_id, file_id, uid=uid)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    try:
        from agentportcore.engine.infrastructure.knowledge.graph.service import purge_graph_for_file

        await purge_graph_for_file(kb_id=kb_id, uid=uid, file_id=file_id)
    except Exception as exc:
        logger.debug(f"graph cleanup skipped for {file_id}: {exc}")

    metrics.incr("knowledge_file_deleted")
    return {"deleted": True, "file_id": file_id}


@router.get("/kbs/{kb_id}/files/{file_id}/chunks")
async def list_file_chunks(kb_id: str, file_id: str, uid: str = "default-user") -> list[dict[str, Any]]:
    from agentportcore.engine.infrastructure.postgres.database import async_session
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk
    from sqlalchemy import select

    async with async_session() as session:
        result = await session.execute(
            select(KnowledgeChunk)
            .where(
                KnowledgeChunk.kb_id == kb_id,
                KnowledgeChunk.file_id == file_id,
                KnowledgeChunk.uid == uid,
                ~KnowledgeChunk.is_deleted,
            )
            .order_by(KnowledgeChunk.chunk_index)
        )
        chunks = result.scalars().all()
        return (
            [
                {
                    "chunk_id": c.id,
                    "chunk_index": c.chunk_index,
                    "content": c.content,
                    "token_count": c.token_count,
                }
                for c in chunks
            ]
            if chunks
            else []
        )


@router.get("/kbs/{kb_id}/files/{file_id}/preview")
async def preview_file(
    kb_id: str,
    file_id: str,
    max_bytes: int = 204800,
    uid: str = "default-user",
) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk, KnowledgeFile
    from sqlalchemy import select

    async with db_manager.read_session(uid=uid) as session:
        result = await session.execute(
            select(KnowledgeFile).where(KnowledgeFile.id == file_id)
        )
        file_row = result.scalar_one_or_none()
        if file_row is None or file_row.kb_id != kb_id or file_row.uid != uid:
            return {"supported": False, "preview_type": "none", "message": "文件不存在或无权限"}

        ct = (file_row.content_type or "").lower()
        text_exts = {"txt", "md", "rst", "org", "csv", "tsv", "log", "yml", "yaml", "toml", "ini", "conf", "json", "xml", "html", "htm", "py", "js", "ts", "java", "c", "cpp", "h", "go", "rs", "sql", "sh", "bash", "zsh", "env", "docx", "doc", "pdf", "pptx", "ppt", "xlsx", "xls", "odt", "rtf", "epub"}
        ext = (Path(file_row.filename).suffix.lstrip(".") or "").lower()
        is_text = (
            ct.startswith("text")
            or ct in ("application/json", "application/xml", "application/pdf",
                      "application/msword", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            or ext in text_exts
        )

        if not is_text:
            return {
                "kb_id": kb_id,
                "file_id": file_id,
                "filename": file_row.filename,
                "content_type": ct,
                "file_size": file_row.file_size,
                "chunk_count": file_row.chunk_count,
                "source_path": file_row.source_path,
                "supported": False,
                "preview_type": "binary",
                "message": f"不支持预览该类型文件（{ct}）",
            }

        chunk_result = await session.execute(
            select(KnowledgeChunk)
            .where(
                KnowledgeChunk.kb_id == kb_id,
                KnowledgeChunk.file_id == file_id,
                KnowledgeChunk.uid == uid,
                ~KnowledgeChunk.is_deleted,
            )
            .order_by(KnowledgeChunk.chunk_index)
        )
        chunks = chunk_result.scalars().all()
        content = "\n\n".join(c.content for c in chunks)
        truncated = len(content.encode("utf-8")) > max_bytes
        if truncated:
            content = content[:max_bytes] + "\n\n... [内容已截断]"

        return {
            "kb_id": kb_id,
            "file_id": file_id,
            "filename": file_row.filename,
            "content_type": ct,
            "file_size": file_row.file_size,
            "chunk_count": file_row.chunk_count,
            "source_path": file_row.source_path,
            "supported": True,
            "preview_type": "text",
            "message": None,
            "content": content,
            "truncated": truncated,
        }


@router.get("/kbs/{kb_id}/files/{file_id}/download")
async def download_file(kb_id: str, file_id: str, uid: str = "default-user") -> StreamingResponse:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk, KnowledgeFile
    from sqlalchemy import select

    async with db_manager.read_session(uid=uid) as session:
        result = await session.execute(
            select(KnowledgeFile).where(KnowledgeFile.id == file_id)
        )
        file_row = result.scalar_one_or_none()
        if file_row is None or file_row.kb_id != kb_id or file_row.uid != uid:
            raise HTTPException(status_code=404, detail="文件不存在或无权限")

    source = Path(file_row.source_path) if file_row.source_path else None
    if source and source.is_file():
        ct = (file_row.content_type or "application/octet-stream").split(";")[0].strip()
        from fastapi.responses import FileResponse
        return FileResponse(
            path=str(source),
            filename=file_row.filename,
            media_type=ct,
        )

    async with db_manager.read_session(uid=uid) as session:
        chunk_result = await session.execute(
            select(KnowledgeChunk)
            .where(
                KnowledgeChunk.kb_id == kb_id,
                KnowledgeChunk.file_id == file_id,
                KnowledgeChunk.uid == uid,
                ~KnowledgeChunk.is_deleted,
            )
            .order_by(KnowledgeChunk.chunk_index)
        )
        chunks = chunk_result.scalars().all()

    if not chunks:
        raise HTTPException(status_code=404, detail="文件已清理且无备份可下载")

    content = "\n\n".join(c.content for c in chunks)
    media = "text/plain; charset=utf-8"
    import urllib.parse
    encoded = urllib.parse.quote(file_row.filename)
    headers = {
        "Content-Disposition": f'attachment; filename="{encoded}"; filename*=UTF-8\'\'{encoded}',
    }
    return StreamingResponse(
        iter([content.encode("utf-8")]),
        media_type=media,
        headers=headers,
    )


@router.post("/kbs/{kb_id}/chunks", response_model=list[str])
async def add_chunks(kb_id: str, req: KnowledgeChunksAddRequest) -> list[str]:
    adapter = get_knowledge_base_adapter()
    try:
        chunk_inputs = [
            ChunkInput(content=c.content, metadata=c.metadata, chunk_index=c.chunk_index) for c in req.chunks
        ]
        ids = await adapter.add_chunks(kb_id, chunk_inputs, uid=req.uid)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    metrics.incr("knowledge_chunks_added", labels={"count": str(len(ids))})
    return ids


@router.put("/kbs/{kb_id}/chunks/{chunk_id}")
async def update_chunk(kb_id: str, chunk_id: str, req: KnowledgeChunkUpdateRequest, uid: str = "default-user"):
    adapter = get_knowledge_base_adapter()
    try:
        await adapter.update_chunk(
            kb_id,
            chunk_id,
            uid=uid,
            content=req.content,
            metadata=req.metadata,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    metrics.incr("knowledge_chunk_updated")
    return {"updated": True, "chunk_id": chunk_id}


@router.delete("/kbs/{kb_id}/chunks/{chunk_id}")
async def delete_chunk(kb_id: str, chunk_id: str, uid: str = "default-user"):
    adapter = get_knowledge_base_adapter()
    await adapter.delete_chunk(kb_id, chunk_id, uid=uid)
    metrics.incr("knowledge_chunk_deleted")
    return {"deleted": True, "chunk_id": chunk_id}


@router.post("/search", response_model=KnowledgeSearchResponse)
@traced("kb_router.search")
async def search(req: KnowledgeSearchMultiRequest) -> KnowledgeSearchResponse:
    from agentportcore.engine.server.deps.knowledge_auth import filter_kbs_by_access

    adapter = get_knowledge_base_adapter()
    accessible_kbs = await filter_kbs_by_access(req.kb_ids, req.uid, capability="read")
    if not accessible_kbs:
        return KnowledgeSearchResponse(
            query=req.query,
            strategy=req.retrieval_strategy or "hybrid_rerank",
            results=[],
            kb_ids=[],
        )
    results = await adapter.search(
        kb_ids=accessible_kbs,
        query=req.query,
        uid=req.uid,
        top_k=req.top_k,
        retrieval_strategy=req.retrieval_strategy,
        filters=req.filters,
        chat_history=req.chat_history,
    )
    metrics.incr("knowledge_search", labels={"kb_count": str(len(accessible_kbs))})
    strategy = results[0].source if results else (req.retrieval_strategy or "hybrid_rerank")
    return KnowledgeSearchResponse(
        query=req.query,
        strategy=strategy,
        results=[_to_result_item(r) for r in results],
        kb_ids=accessible_kbs,
    )


@router.get("/kbs/{kb_id}/graph")
async def get_kb_graph(kb_id: str, uid: str = "default-user", depth: int = 3, limit: int = 100) -> dict:
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="read")
    try:
        from agentportcore.engine.infrastructure.knowledge.graph.pg_repository import PgGraphRepository

        repo = PgGraphRepository()
        entities = await repo.find_entities(uid=uid, name="", limit=limit, kb_id=kb_id)
        relations = []
        if entities:
            entity_ids = [e.get("id") for e in entities if e.get("id")]
            seen_edges: set[tuple[str, str, str]] = set()
            for eid in entity_ids[:20]:
                sub = await repo.traverse(uid=uid, start_id=eid, max_depth=1, kb_id=kb_id)
                for r in sub.get("relations", []):
                    key = (r.get("source", ""), r.get("target", ""), r.get("type", ""))
                    if key not in seen_edges:
                        seen_edges.add(key)
                        relations.append(r)
        if not entities:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk
            from sqlalchemy import select

            async with db_manager.session() as session:
                result = await session.execute(select(KnowledgeChunk).where(KnowledgeChunk.kb_id == kb_id).limit(10))
                chunks = result.scalars().all()
                entities = [
                    {
                        "id": f"chunk_{c.id}",
                        "name": c.content[:80] if c.content else f"Chunk {c.id}",
                        "type": "chunk",
                    }
                    for c in chunks
                ]
        return {"nodes": entities, "edges": relations}
    except Exception:
        return {"nodes": [], "edges": []}


@router.post("/kbs/{kb_id}/search", response_model=KnowledgeSearchResponse)
async def search_single_kb(kb_id: str, req: KnowledgeSearchSingleRequest) -> KnowledgeSearchResponse:
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, req.uid, capability="read")
    adapter = get_knowledge_base_adapter()
    results = await adapter.search(
        kb_ids=[kb_id],
        query=req.query,
        uid=req.uid,
        top_k=req.top_k,
        retrieval_strategy=req.retrieval_strategy,
        chat_history=req.chat_history,
    )
    metrics.incr("knowledge_search", labels={"kb_count": "1"})
    strategy = results[0].source if results else (req.retrieval_strategy or "hybrid_rerank")
    return KnowledgeSearchResponse(
        query=req.query,
        strategy=strategy,
        results=[_to_result_item(r) for r in results],
        kb_ids=[kb_id],
    )


@router.post("/search/stream")
@traced("kb_router.search_stream")
async def search_stream(req: KnowledgeSearchMultiRequest) -> StreamingResponse:
    from agentportcore.engine.server.deps.knowledge_auth import filter_kbs_by_access

    async def _event_stream():
        import json as _json

        accessible_kbs = await filter_kbs_by_access(req.kb_ids, req.uid, capability="read")
        if not accessible_kbs:
            yield f"event: meta\ndata: {_json.dumps({'query': req.query, 'kb_ids': [], 'strategy': None, 'total': 0, 'done': True})}\n\n"
            return

        yield f"event: meta_start\ndata: {_json.dumps({'query': req.query, 'kb_ids': accessible_kbs})}\n\n"

        adapter = get_knowledge_base_adapter()
        results = await adapter.search(
            kb_ids=accessible_kbs,
            query=req.query,
            uid=req.uid,
            top_k=req.top_k,
            retrieval_strategy=req.retrieval_strategy,
            filters=req.filters,
            chat_history=req.chat_history,
        )

        strategy = results[0].source if results else (req.retrieval_strategy or "hybrid_rerank")

        if results and results[0].metadata:
            provenance = results[0].metadata.get("_provenance") if isinstance(results[0].metadata, dict) else None
            if provenance:
                yield f"event: provenance\ndata: {_json.dumps(provenance, default=str)}\n\n"

        for idx, r in enumerate(results):
            item = _to_result_item(r)
            yield f"event: hit\ndata: {_json.dumps({'index': idx, 'item': item.model_dump(exclude_none=True)}, default=str)}\n\n"

        yield f"event: done\ndata: {_json.dumps({'query': req.query, 'strategy': strategy, 'kb_ids': accessible_kbs, 'total': len(results)})}\n\n"

    return StreamingResponse(_event_stream(), media_type="text/event-stream")


@router.get("/stats", response_model=KnowledgeStatsResponse)
async def knowledge_stats(uid: str = "default-user") -> KnowledgeStatsResponse:
    adapter = get_knowledge_base_adapter()
    stats = await adapter.get_stats(uid=uid)
    return KnowledgeStatsResponse(**stats)


@router.post("/graph-extract")
async def graph_extract(
    uid: str = "default-user",
    kb_id: str | None = None,
    file_path: str | None = None,
    text: str | None = None,
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.graph.retriever import extract_and_store_graph
    from agentportcore.engine.infrastructure.knowledge.parsers.registry import ParserRegistry
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    if kb_id:
        await require_kb_access(kb_id, uid, capability="write")

    source_text = ""
    if file_path:
        parser = ParserRegistry.get().get_by_file(file_path)
        if not parser:
            raise HTTPException(status_code=400, detail=f"No parser for {file_path}")
        source_text = await parser.parse(file_path)
    elif text:
        source_text = text
    else:
        raise HTTPException(status_code=400, detail="Provide either file_path or text")

    if not source_text.strip():
        raise HTTPException(status_code=400, detail="Empty source content")

    result = await extract_and_store_graph(uid, source_text, kb_id=kb_id)
    metrics.incr("knowledge_graph_extracted", labels={"entities": str(result.get("entities_count", 0))})
    return result


@router.get("/kbs/{kb_id}/acl-check")
async def check_kb_acl(
    kb_id: str,
    capability: str = "read",
    uid: str = "default-user",
) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    granted = await get_permission_adapter().authorize(
        resource_type="kb",
        resource_id=kb_id,
        uid=uid,
        action=capability,
    )
    return {"kb_id": kb_id, "capability": capability, "granted": granted}


@router.post("/kbs/{kb_id}/acls", response_model=KnowledgeACLResponse)
async def grant_acl(
    kb_id: str,
    req: KnowledgeACLGrantRequest,
    uid: str = "default-user",
) -> KnowledgeACLResponse:
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    await get_permission_adapter().grant(
        resource_type="kb",
        resource_id=kb_id,
        subject_type=req.subject_type,
        subject_id=req.grantee_uid,
        role=req.role,
        tenant_id="global",
    )
    metrics.incr("knowledge_acl_granted")
    return KnowledgeACLResponse(
        kb_id=kb_id,
        grantee_uid=req.grantee_uid,
        subject_type=req.subject_type,
        role=req.role,
        created_at="",
    )


@router.get("/kbs/{kb_id}/acls", response_model=list[KnowledgeACLResponse])
async def list_acls(kb_id: str, uid: str = "default-user") -> list[KnowledgeACLResponse]:
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    rows = await get_permission_adapter().list_permissions("kb", kb_id)
    return [
        KnowledgeACLResponse(
            kb_id=kb_id,
            grantee_uid=r["subject_id"],
            subject_type=r["subject_type"],
            role=r["role"],
            created_at=r.get("created_at").isoformat() if r.get("created_at") else "",
        )
        for r in rows
    ]


@router.delete("/kbs/{kb_id}/acls/{grantee_uid}")
async def revoke_acl(
    kb_id: str,
    grantee_uid: str,
    subject_type: Literal["user", "group", "tenant"] = "user",
    uid: str = "default-user",
):
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    await get_permission_adapter().revoke("kb", kb_id, subject_type, grantee_uid)
    metrics.incr("knowledge_acl_revoked")
    return {"revoked": True, "grantee_uid": grantee_uid, "subject_type": subject_type}


@router.post("/kbs/{kb_id}/folders", response_model=KnowledgeFileResponse)
async def create_folder(
    kb_id: str,
    req: KnowledgeFolderCreateRequest,
    uid: str = "default-user",
) -> KnowledgeFileResponse:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access
    from sqlalchemy import select

    await require_kb_access(kb_id, uid, capability="write")

    import uuid as _uuid

    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="文件夹名不能为空")

    if req.parent_id:
        async with db_manager.read_session(uid=uid) as db:
            parent = await db.get(KnowledgeFile, req.parent_id)
            if parent is None or parent.kb_id != kb_id or not parent.is_folder:
                raise HTTPException(status_code=400, detail="父目录不存在或不是文件夹")

    async with db_manager.session(uid=uid) as db:
        dup_stmt = select(KnowledgeFile).where(
            KnowledgeFile.kb_id == kb_id,
            KnowledgeFile.parent_id == req.parent_id,
            KnowledgeFile.filename == name,
            KnowledgeFile.is_folder.is_(True),
        )
        dup = (await db.execute(dup_stmt)).scalar_one_or_none()
        if dup:
            raise HTTPException(status_code=409, detail=f"该目录下已存在同名文件夹：{name}")

        folder = KnowledgeFile(
            id=_uuid.uuid4().hex,
            kb_id=kb_id,
            uid=uid,
            filename=name,
            content_type="folder",
            status="active",
            parent_id=req.parent_id,
            is_folder=True,
        )
        db.add(folder)
        await db.flush()
    metrics.incr("knowledge_folder_created")
    return _file_to_response(folder)


@router.get("/kbs/{kb_id}/folders/children")
async def list_folder_children(
    kb_id: str,
    parent_id: str | None = None,
    uid: str = "default-user",
) -> list[KnowledgeFileResponse]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access
    from sqlalchemy import select

    await require_kb_access(kb_id, uid, capability="read")

    async with db_manager.read_session(uid=uid) as db:
        stmt = select(KnowledgeFile).where(KnowledgeFile.kb_id == kb_id, KnowledgeFile.uid == uid)
        if parent_id is None:
            stmt = stmt.where(KnowledgeFile.parent_id.is_(None))
        else:
            stmt = stmt.where(KnowledgeFile.parent_id == parent_id)
        stmt = stmt.order_by(KnowledgeFile.is_folder.desc(), KnowledgeFile.filename.asc())
        rows = (await db.execute(stmt)).scalars().all()
    return [_file_to_response(r) for r in rows]


@router.put("/kbs/{kb_id}/folders/{folder_id}/move")
async def move_folder(
    kb_id: str,
    folder_id: str,
    target_parent_id: str | None = None,
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="write")

    async with db_manager.session(uid=uid) as db:
        row = await db.get(KnowledgeFile, folder_id)
        if row is None or row.kb_id != kb_id or not row.is_folder:
            raise HTTPException(status_code=404, detail="folder not found")
        row.parent_id = target_parent_id
    metrics.incr("knowledge_folder_moved")
    return {"moved": True, "folder_id": folder_id, "new_parent_id": target_parent_id}


@router.delete("/kbs/{kb_id}/folders/{folder_id}")
async def delete_folder(
    kb_id: str,
    folder_id: str,
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk, KnowledgeFile
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access
    from sqlalchemy import delete, select

    await require_kb_access(kb_id, uid, capability="write")

    async with db_manager.session(uid=uid) as db:
        folder_row = await db.get(KnowledgeFile, folder_id)
        if folder_row is None or folder_row.kb_id != kb_id or not folder_row.is_folder:
            raise HTTPException(status_code=404, detail="folder not found")

        all_ids: set[str] = {folder_id}
        all_files: list[KnowledgeFile] = [folder_row]
        queue: list[str] = [folder_id]
        while queue:
            batch = queue[:]
            queue.clear()
            result = await db.execute(
                select(KnowledgeFile).where(
                    KnowledgeFile.kb_id == kb_id,
                    KnowledgeFile.parent_id.in_(batch),
                )
            )
            children = list(result.scalars().all())
            for child in children:
                if child.id not in all_ids:
                    all_ids.add(child.id)
                    all_files.append(child)
                    queue.append(child.id)

        file_count = sum(1 for f in all_files if not f.is_folder)
        folder_count = sum(1 for f in all_files if f.is_folder) - 1

        await db.execute(delete(KnowledgeFile).where(KnowledgeFile.id.in_(all_ids)))
        await db.execute(
            KnowledgeChunk.__table__.update().where(KnowledgeChunk.file_id.in_(all_ids)).values(is_deleted=True)
        )

    metrics.incr("knowledge_folder_deleted")
    return {
        "deleted": True,
        "folder_id": folder_id,
        "folders_removed": folder_count,
        "files_removed": file_count,
        "total_removed": len(all_ids) - 1,
    }


@router.get("/kbs/{kb_id}/chunks/{chunk_id}/versions")
async def list_chunk_versions(
    kb_id: str,
    chunk_id: str,
    uid: str = "default-user",
) -> list[dict]:
    from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="read")
    adapter = get_knowledge_base_adapter()
    return await adapter.list_chunk_versions(kb_id, chunk_id, uid=uid)


@router.post("/kbs/{kb_id}/chunks/{chunk_id}/versions/{version_id}/restore")
async def restore_chunk_version(
    kb_id: str,
    chunk_id: str,
    version_id: str,
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="write")
    adapter = get_knowledge_base_adapter()
    try:
        await adapter.restore_chunk_version(kb_id, chunk_id, version_id, uid=uid)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    metrics.incr("knowledge_chunk_version_restored")
    return {"restored": True, "chunk_id": chunk_id, "version_id": version_id}


@router.post("/kbs/{kb_id}/reindex")
async def reindex_kb(
    kb_id: str,
    new_embedding_model: str | None = None,
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.reindex import submit_reindex
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="write")
    try:
        return await submit_reindex(kb_id=kb_id, uid=uid, new_embedding_model=new_embedding_model)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/kbs/{kb_id}/reindex/{task_id}")
async def get_reindex_task(
    kb_id: str,
    task_id: str,
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.reindex import get_reindex_status
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="read")
    status = await get_reindex_status(task_id)
    if status is None:
        raise HTTPException(status_code=404, detail=f"reindex task {task_id} not found")
    return status


@router.get("/kbs/{kb_id}/reindex")
async def list_reindex_tasks(
    kb_id: str,
    uid: str = "default-user",
    limit: int = 20,
) -> dict:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeReindexTask
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access
    from sqlalchemy import select

    await require_kb_access(kb_id, uid, capability="read")

    async with db_manager.read_session() as db:
        stmt = (
            select(KnowledgeReindexTask)
            .where(
                KnowledgeReindexTask.kb_id == kb_id,
            )
            .order_by(KnowledgeReindexTask.created_at.desc())
            .limit(limit)
        )
        rows = (await db.execute(stmt)).scalars().all()

    return {
        "tasks": [
            {
                "id": r.id,
                "status": r.status,
                "progress_percent": r.progress_percent,
                "error_message": r.error_message,
                "new_embedding_model": r.new_embedding_model,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in rows
        ],
    }


@router.post("/kbs/{kb_id}/upload", response_model=dict)
@traced("kb_router.upload")
async def upload_file(
    kb_id: str,
    file: UploadFile = File(...),
    chunking_strategy: str | None = Form(default=None),
    parent_id: str | None = Form(default=None),
    uid: str = "default-user",
) -> dict:
    import tempfile

    from agentportcore.engine.infrastructure.knowledge.ingest_queue import submit_ingest
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="write")

    suffix = Path(file.filename or file.filename or "unknown").suffix
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        tmp_path = tmp.name

    try:
        task = await submit_ingest(
            kb_id=kb_id,
            uid=uid,
            file_path=tmp_path,
            file_name=file.filename,
            chunking_strategy=chunking_strategy,
            parent_id=parent_id,
        )
        metrics.incr("knowledge_file_uploaded")
        return {
            "task_id": task.id,
            "status": task.status,
            "kb_id": kb_id,
            "original_filename": file.filename,
            "staged_path": tmp_path,
        }
    except Exception:
        with contextlib.suppress(Exception):
            Path(tmp_path).unlink(missing_ok=True)
        raise



@router.post("/kbs/{kb_id}/upload/batch", response_model=dict)
@traced("kb_router.upload_batch", attr_keys=("kb_id",))
async def upload_files_batch(
    kb_id: str,
    files: list[UploadFile] = File(...),
    chunking_strategy: str | None = Form(default=None),
    parent_id: str | None = Form(default=None),
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.ingest_queue import submit_ingest
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="write")

    results = []
    errors = []
    success_count = 0
    duplicate_count = 0

    async def _handle_one(file: UploadFile):
        nonlocal success_count, duplicate_count
        suffix = Path(file.filename or "unknown").suffix
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(await file.read())
            tmp_path = tmp.name
        try:
            task = await submit_ingest(
                kb_id=kb_id,
                uid=uid,
                file_path=tmp_path,
                file_name=file.filename,
                chunking_strategy=chunking_strategy,
                parent_id=parent_id,
            )
            if task.id.startswith("dedup_"):
                duplicate_count += 1
            else:
                success_count += 1
            return {"filename": file.filename, "task_id": task.id, "status": task.status}
        except Exception as exc:
            with contextlib.suppress(Exception):
                Path(tmp_path).unlink(missing_ok=True)
            errors.append({"filename": file.filename, "error": str(exc)})
            return None

    results = await asyncio.gather(*[_handle_one(f) for f in files])
    results = [r for r in results if r is not None]

    metrics.observe("knowledge_upload_batch_count", len(files), labels={"status": "ok"})
    return {
        "kb_id": kb_id,
        "total": len(files),
        "success": success_count,
        "duplicate": duplicate_count,
        "failed": len(files) - success_count - duplicate_count,
        "tasks": results,
        "errors": errors,
    }

@router.post("/kbs/{kb_id}/ingest-queue")
async def queue_ingest(
    kb_id: str,
    file_path: str,
    chunking_strategy: str | None = None,
    parent_id: str | None = None,
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.ingest_queue import submit_ingest
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="write")
    task = await submit_ingest(
        kb_id=kb_id,
        uid=uid,
        file_path=file_path,
        chunking_strategy=chunking_strategy,
        parent_id=parent_id,
    )
    metrics.incr("knowledge_ingest_queued")
    return {
        "task_id": task.id,
        "status": task.status,
        "kb_id": kb_id,
        "file_path": file_path,
    }


@router.get("/ingest-tasks")
async def list_ingest_tasks(
    kb_id: str | None = None,
    status: str | None = None,
    uid: str = "default-user",
    limit: int = 50,
) -> list[dict]:
    from agentportcore.engine.infrastructure.knowledge.ingest_queue import list_ingest_tasks

    tasks = await list_ingest_tasks(kb_id=kb_id, uid=uid, status=status, limit=limit)
    return [
        {
            "id": t.id,
            "kb_id": t.kb_id,
            "status": t.status,
            "file_path": t.file_path,
            "file_name": t.file_name,
            "file_id": t.file_id,
            "chunks_written": t.chunks_written,
            "error_message": t.error_message,
            "retry_count": t.retry_count,
            "progress_percent": t.progress_percent,
        }
        for t in tasks
    ]


@router.post("/{kb_id}/benchmarks")
async def generate_benchmarks(
    kb_id: str,
    max_questions: int = 50,
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.evaluations.service import generate_and_save_benchmark
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="read")
    benchmark = await generate_and_save_benchmark(kb_id, uid=uid, max_questions=max_questions)
    metrics.incr("knowledge_benchmark_generated", labels={"kb_id": kb_id})
    return {"kb_id": kb_id, "count": len(benchmark), "questions": [{"id": b.id, "query": b.query} for b in benchmark[:10]]}


@router.get("/{kb_id}/benchmarks")
async def list_benchmarks(
    kb_id: str,
    limit: int = 200,
    uid: str = "default-user",
) -> list[dict]:
    from agentportcore.engine.infrastructure.knowledge.evaluations.service import list_benchmarks as _list
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    await require_kb_access(kb_id, uid, capability="read")
    return await _list(kb_id, uid=uid, limit=limit)


@router.delete("/benchmarks/{benchmark_id}")
async def delete_benchmark(benchmark_id: str, uid: str = "default-user") -> dict:
    from agentportcore.engine.infrastructure.knowledge.evaluations.service import delete_benchmark as _delete

    await _delete(benchmark_id, uid=uid)
    return {"id": benchmark_id, "deleted": True}


@router.post("/evaluations")
async def run_evaluation(
    req: dict[str, Any],
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.evaluations.service import run_evaluation as _run

    kb_ids = req.get("kb_ids") or req.get("kb_id")
    if not kb_ids:
        raise HTTPException(status_code=400, detail="kb_ids or kb_id is required")
    if isinstance(kb_ids, str):
        kb_ids = [kb_ids]

    for kid in kb_ids:
        from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

        await require_kb_access(kid, uid, capability="read")

    run_id = await _run(
        kb_ids,
        uid=uid,
        strategy=req.get("strategy", "hybrid_rerank"),
        top_k=req.get("top_k", 10),
        benchmark_id=req.get("benchmark_id"),
        run_llm_judge=bool(req.get("run_llm_judge", False)),
        triggered_by=req.get("triggered_by"),
    )
    metrics.incr("knowledge_evaluation_run", labels={"strategy": req.get("strategy", "hybrid_rerank")})
    return {"run_id": run_id, "kb_ids": kb_ids, "strategy": req.get("strategy", "hybrid_rerank")}


@router.get("/evaluations")
async def list_evaluations(
    kb_id: str | None = None,
    limit: int = 50,
    uid: str = "default-user",
) -> list[dict]:
    from agentportcore.engine.infrastructure.knowledge.evaluations.service import list_evaluation_runs

    kb_ids = [kb_id] if kb_id else None
    return await list_evaluation_runs(kb_ids, uid=uid, limit=limit)


@router.get("/evaluations/{run_id}")
async def get_evaluation(run_id: str, uid: str = "default-user") -> dict:
    from agentportcore.engine.infrastructure.knowledge.evaluations.service import get_evaluation_run

    result = await get_evaluation_run(run_id, uid=uid)
    if result is None:
        raise HTTPException(status_code=404, detail="evaluation run not found")
    return result


@router.post("/evaluations/compare")
async def run_strategy_comparison(
    req: dict[str, Any],
    uid: str = "default-user",
) -> dict:
    from agentportcore.engine.infrastructure.knowledge.evaluations.service import run_strategy_comparison_saved

    kb_ids = req.get("kb_ids") or req.get("kb_id")
    if not kb_ids:
        raise HTTPException(status_code=400, detail="kb_ids or kb_id is required")
    if isinstance(kb_ids, str):
        kb_ids = [kb_ids]

    for kid in kb_ids:
        from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

        await require_kb_access(kid, uid, capability="read")

    strategies = req.get("strategies")
    top_k = req.get("top_k", 10)

    run_ids = await run_strategy_comparison_saved(kb_ids, uid=uid, strategies=strategies, top_k=top_k)
    return {"run_ids": run_ids, "kb_ids": kb_ids, "strategies": strategies or ["hybrid_rerank", "hybrid", "vector", "bm25"]}

@router.get("/ingest-tasks/{task_id}/stream")
async def stream_ingest_progress(
    task_id: str,
    uid: str = "default-user",
    poll_interval_ms: int = 800,
    max_duration_seconds: int = 1800,
) -> Any:
    import asyncio
    import json
    import time

    from sse_starlette.sse import EventSourceResponse

    from agentportcore.engine.infrastructure.knowledge.ingest_queue import get_ingest_task
    from agentportcore.engine.server.deps.knowledge_auth import require_kb_access

    initial = await get_ingest_task(task_id)
    if initial is None:
        raise HTTPException(status_code=404, detail="ingest task not found")
    await require_kb_access(initial.kb_id, uid, capability="read")

    async def _event_gen():
        start = time.time()
        last_state: dict[str, Any] = {}
        while True:
            if time.time() - start > max_duration_seconds:
                yield {"event": "timeout", "data": json.dumps({"message": "stream timeout"})}
                break

            task = await get_ingest_task(task_id)
            if task is None:
                yield {"event": "error", "data": json.dumps({"message": "task disappeared"})}
                break

            payload = {
                "task_id": task.id,
                "kb_id": task.kb_id,
                "status": task.status,
                "progress_percent": task.progress_percent,
                "chunks_written": task.chunks_written,
                "file_name": task.file_name,
                "file_id": task.file_id,
                "retry_count": task.retry_count,
                "error_message": task.error_message,
            }

            if payload != last_state:
                yield {"event": "progress", "data": json.dumps(payload)}
                last_state = payload

            if task.status in ("completed", "failed", "cancelled"):
                yield {"event": task.status, "data": json.dumps(payload)}
                break

            await asyncio.sleep(poll_interval_ms / 1000.0)

    return EventSourceResponse(_event_gen())


# ── Prompt Template Endpoints ──────────────────────────────────────────

@router.get("/prompt-templates")
async def list_prompt_templates(
    uid: str = "default-user",
    scene: str | None = None,
    limit: int = 100,
) -> Any:
    from agentportcore.engine.infrastructure.knowledge.prompt_templates import (
        ensure_default_templates,
        list_templates,
    )

    await ensure_default_templates(uid=uid)
    return {"templates": await list_templates(uid=uid, scene=scene, limit=limit)}


@router.post("/prompt-templates")
async def create_prompt_template(
    body: dict[str, Any],
    uid: str = "default-user",
) -> Any:
    from agentportcore.engine.infrastructure.knowledge.prompt_templates import create_template

    required = ["name", "template_text"]
    for r in required:
        if not body.get(r):
            raise HTTPException(status_code=400, detail=f"missing required field: {r}")

    return await create_template(
        uid=uid,
        name=body["name"],
        scene=body.get("scene", "chat"),
        template_text=body["template_text"],
        description=body.get("description"),
        context_prefix=body.get("context_prefix"),
        context_suffix=body.get("context_suffix"),
        question_prefix=body.get("question_prefix"),
        variable_schema=body.get("variable_schema"),
        variables=body.get("variables"),
    )


@router.get("/prompt-templates/{template_id}")
async def get_prompt_template(
    template_id: str,
    uid: str = "default-user",
) -> Any:
    from agentportcore.engine.infrastructure.knowledge.prompt_templates import get_template

    result = await get_template(template_id, uid=uid)
    if result is None:
        raise HTTPException(status_code=404, detail="template not found")
    return result


@router.put("/prompt-templates/{template_id}")
async def update_prompt_template(
    template_id: str,
    body: dict[str, Any],
    uid: str = "default-user",
) -> Any:
    from agentportcore.engine.infrastructure.knowledge.prompt_templates import update_template

    result = await update_template(template_id, uid=uid, **body)
    if result is None:
        raise HTTPException(status_code=404, detail="template not found")
    return result


@router.delete("/prompt-templates/{template_id}")
async def delete_prompt_template(
    template_id: str,
    uid: str = "default-user",
) -> Any:
    from agentportcore.engine.infrastructure.knowledge.prompt_templates import delete_template

    ok = await delete_template(template_id, uid=uid)
    if not ok:
        raise HTTPException(status_code=404, detail="template not found or is system default")
    return {"ok": True}


@router.get("/prompt-templates/by-scene/{scene}")
async def get_prompt_template_by_scene(
    scene: str,
    uid: str = "default-user",
) -> Any:
    from agentportcore.engine.infrastructure.knowledge.prompt_templates import (
        ensure_default_templates,
        get_template_for_scene,
    )

    await ensure_default_templates(uid=uid)
    result = await get_template_for_scene(scene, uid=uid)
    if result is None:
        raise HTTPException(status_code=404, detail=f"no template for scene: {scene}")
    return result


@router.post("/prompt-templates/render")
async def render_prompt_template(
    body: dict[str, Any],
    uid: str = "default-user",
) -> Any:
    from agentportcore.engine.infrastructure.knowledge.prompt_templates import (
        get_template_for_scene,
        render_template,
    )

    template_id = body.get("template_id")
    scene = body.get("scene", "chat")
    context_text = body.get("context_text", "")
    question = body.get("question", "")
    extra_vars = body.get("extra_vars")

    if template_id:
        from agentportcore.engine.infrastructure.knowledge.prompt_templates import get_template

        template = await get_template(template_id, uid=uid)
        if template is None:
            raise HTTPException(status_code=404, detail="template not found")
    else:
        from agentportcore.engine.infrastructure.knowledge.prompt_templates import ensure_default_templates

        await ensure_default_templates(uid=uid)
        template = await get_template_for_scene(scene, uid=uid)
        if template is None:
            raise HTTPException(status_code=404, detail=f"no template for scene: {scene}")

    rendered = render_template(
        template,
        context_text=context_text,
        question=question,
        extra_vars=extra_vars,
    )
    return {"rendered_prompt": rendered, "template_id": template["id"], "scene": template["scene"]}