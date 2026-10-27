from __future__ import annotations

from typing import Any


def _chunk_to_node(chunk: dict[str, Any]) -> dict[str, Any]:
    metadata = chunk.get("metadata") or {}
    idx = chunk.get("chunk_index", 0)
    content = chunk.get("content", "")
    short_label = content[:80] + ("..." if len(content) > 80 else "")
    return {
        "id": str(idx),
        "label": short_label,
        "content": content,
        "metadata": metadata,
        "children": [],
    }


async def export_chunks_as_mindmap(kb_id: str, max_depth: int = 3) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk as ChunkModel
    from sqlalchemy import select

    async with db_manager.read_session() as db:
        r = await db.execute(
            select(ChunkModel).where(ChunkModel.kb_id == kb_id, ChunkModel.is_deleted.is_(False)).order_by(
                ChunkModel.chunk_index.asc()
            )
        )
        rows = r.scalars().all()

    if not rows:
        return {"root": {"id": kb_id, "label": "Empty Knowledge Base", "children": []}, "format": "mindmap"}

    nodes: list[dict[str, Any]] = []
    for row in rows:
        meta = row.extra_metadata or {}
        nodes.append(
            {
                "id": str(row.id),
                "chunk_index": row.chunk_index,
                "content": row.content,
                "token_count": row.token_count,
                "file_id": row.file_id,
                "metadata": meta,
                "freshness_score": meta.get("freshness_score"),
            }
        )

    root_label = f"KB {kb_id} ({len(nodes)} chunks)"
    root = {"id": kb_id, "label": root_label, "children": []}

    if max_depth <= 1:
        root["children"] = [_chunk_to_node(n) for n in nodes]
        return {"root": root, "format": "mindmap", "total_chunks": len(nodes)}

    groups: dict[str, list[dict[str, Any]]] = {}
    for node in nodes:
        file_id = node.get("file_id") or "unknown"
        groups.setdefault(file_id, []).append(node)

    for file_id, group_chunks in groups.items():
        group_label = f"File {file_id[:8]}... ({len(group_chunks)} chunks)"
        group_node = {"id": f"group_{file_id}", "label": group_label, "children": []}

        if max_depth >= 3:
            sub_groups: dict[int, list[dict[str, Any]]] = {}
            for c in group_chunks:
                ci = c.get("chunk_index", 0)
                bucket = ci // 10
                sub_groups.setdefault(bucket, []).append(c)

            for bucket, bchunks in sorted(sub_groups.items()):
                bucket_label = f"Chunks {bucket * 10}-{bucket * 10 + len(bchunks) - 1}"
                bucket_node = {"id": f"bucket_{file_id}_{bucket}", "label": bucket_label, "children": []}
                for c in bchunks:
                    bucket_node["children"].append(_chunk_to_node(c))
                group_node["children"].append(bucket_node)
        else:
            for c in group_chunks:
                group_node["children"].append(_chunk_to_node(c))

        root["children"].append(group_node)

    return {
        "root": root,
        "format": "mindmap",
        "total_chunks": len(nodes),
        "total_groups": len(groups),
    }


async def export_chunks_as_markdown(kb_id: str) -> str:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk as ChunkModel
    from sqlalchemy import select

    async with db_manager.read_session() as db:
        r = await db.execute(
            select(ChunkModel).where(ChunkModel.kb_id == kb_id, ChunkModel.is_deleted.is_(False)).order_by(
                ChunkModel.file_id.asc(), ChunkModel.chunk_index.asc()
            )
        )
        rows = r.scalars().all()

    if not rows:
        return f"# Knowledge Base {kb_id}\n\n*(empty)*\n"

    lines: list[str] = [f"# Knowledge Base {kb_id}", "", f"**Total chunks:** {len(rows)}", ""]

    current_file = None
    for row in rows:
        if row.file_id != current_file:
            current_file = row.file_id
            lines.append("")
            lines.append(f"## File: `{current_file}`")
            lines.append("")

        lines.append(f"### Chunk #{row.chunk_index}")
        lines.append("")
        lines.append(row.content)
        lines.append("")

    return "\n".join(lines)
