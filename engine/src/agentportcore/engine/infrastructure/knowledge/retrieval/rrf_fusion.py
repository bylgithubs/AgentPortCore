from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.infrastructure.observability.otel_tracer import traced

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.vector_store import VectorHit
    from agentportcore.engine.infrastructure.knowledge.retrieval.sparse_retriever import SparseHit


@dataclass
class FusedHit:
    chunk_id: str
    content: str
    kb_id: str | None = None
    uid: str | None = None
    file_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    dense_score: float | None = None
    sparse_score: float | None = None
    graph_score: float | None = None
    trgm_score: float | None = None
    rrf_score: float = 0.0


@traced("retrieval.rrf_fuse")
def rrf_fuse(
    dense_hits: list[VectorHit],
    sparse_hits: list[SparseHit],
    *,
    graph_hits: list[Any] | None = None,
    trgm_hits: list[SparseHit] | None = None,
    k: int = 60,
    dense_weight: float = 0.6,
    sparse_weight: float = 0.4,
    graph_weight: float = 0.2,
    trgm_weight: float = 0.15,
) -> list[FusedHit]:
    scores: dict[str, float] = {}
    hit_map: dict[str, FusedHit] = {}

    for rank, hit in enumerate(dense_hits, start=1):
        cid = hit.chunk_id
        rrf = 1.0 / (k + rank)
        scores[cid] = scores.get(cid, 0.0) + dense_weight * rrf
        if cid not in hit_map:
            hit_map[cid] = FusedHit(
                chunk_id=cid,
                content=hit.content,
                metadata=hit.metadata,
                dense_score=hit.score,
                sparse_score=None,
                graph_score=None,
                trgm_score=None,
                rrf_score=0.0,
                kb_id=hit.kb_id,
                uid=hit.uid,
                file_id=hit.file_id,
            )
        else:
            hit_map[cid].dense_score = hit.score

    for rank, hit in enumerate(sparse_hits, start=1):
        cid = hit.chunk_id
        rrf = 1.0 / (k + rank)
        scores[cid] = scores.get(cid, 0.0) + sparse_weight * rrf
        if cid not in hit_map:
            hit_map[cid] = FusedHit(
                chunk_id=cid,
                content=hit.content,
                metadata=hit.metadata,
                dense_score=None,
                sparse_score=hit.score,
                graph_score=None,
                trgm_score=None,
                rrf_score=0.0,
                kb_id=hit.kb_id,
                uid=hit.uid,
                file_id=hit.file_id,
            )
        else:
            hit_map[cid].sparse_score = hit.score

    if graph_hits:
        for rank, hit in enumerate(graph_hits, start=1):
            cid = hit.chunk_id
            rrf = 1.0 / (k + rank)
            scores[cid] = scores.get(cid, 0.0) + graph_weight * rrf
            if cid not in hit_map:
                hit_map[cid] = FusedHit(
                    chunk_id=cid,
                    content=hit.content,
                    metadata=hit.metadata,
                    dense_score=None,
                    sparse_score=None,
                    graph_score=hit.score,
                    trgm_score=None,
                    rrf_score=0.0,
                    kb_id=getattr(hit, "kb_id", None),
                    uid=getattr(hit, "uid", None),
                    file_id=getattr(hit, "file_id", None),
                )
            else:
                hit_map[cid].graph_score = hit.score

    if trgm_hits:
        for rank, hit in enumerate(trgm_hits, start=1):
            cid = hit.chunk_id
            rrf = 1.0 / (k + rank)
            scores[cid] = scores.get(cid, 0.0) + trgm_weight * rrf
            if cid not in hit_map:
                hit_map[cid] = FusedHit(
                    chunk_id=cid,
                    content=hit.content,
                    metadata=hit.metadata,
                    dense_score=None,
                    sparse_score=None,
                    graph_score=None,
                    trgm_score=hit.score,
                    rrf_score=0.0,
                    kb_id=hit.kb_id,
                    uid=hit.uid,
                    file_id=hit.file_id,
                )
            else:
                hit_map[cid].trgm_score = hit.score

    for cid in scores:
        hit_map[cid].rrf_score = scores[cid]

    sorted_ids = sorted(scores, key=lambda x: scores[x], reverse=True)
    return [hit_map[cid] for cid in sorted_ids]
