from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Any


@dataclass
class CompressedChunk:
    content: str
    score: float
    source: str | None = None
    kb_id: str | None = None
    file_id: str | None = None
    merged_from: list[str] | None = None
    original_count: int = 1


@dataclass
class CompressionReport:
    input_chunks: int
    output_chunks: int
    input_tokens: int
    output_tokens: int
    compression_ratio: float
    merged_groups: int
    truncated: bool


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return math.ceil(len(text) / 4)


def _dedupe_by_hash(chunks: list[CompressedChunk]) -> list[CompressedChunk]:
    seen: set[str] = set()
    out: list[CompressedChunk] = []
    for c in chunks:
        h = uuid.uuid5(uuid.NAMESPACE_URL, c.content).hex
        if h in seen:
            continue
        seen.add(h)
        out.append(c)
    return out


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    sa = set(a.split())
    sb = set(b.split())
    if not sa or not sb:
        return 0.0
    inter = len(sa & sb)
    union = len(sa | sb)
    return inter / union if union > 0 else 0.0


def _merge_similar(
    chunks: list[CompressedChunk],
    *,
    similarity_threshold: float = 0.85,
    max_group_size: int = 5,
) -> list[CompressedChunk]:
    if len(chunks) <= 1 or similarity_threshold >= 1.0:
        return chunks

    used: list[bool] = [False] * len(chunks)
    merged: list[CompressedChunk] = []

    for i in range(len(chunks)):
        if used[i]:
            continue
        group = [chunks[i]]
        used[i] = True

        for j in range(i + 1, len(chunks)):
            if used[j] or len(group) >= max_group_size:
                continue
            if _similarity(chunks[i].content, chunks[j].content) >= similarity_threshold:
                group.append(chunks[j])
                used[j] = True

        if len(group) == 1:
            merged.append(group[0])
        else:
            primary = max(group, key=lambda g: g.score)
            merged.append(
                CompressedChunk(
                    content=primary.content,
                    score=primary.score,
                    source=primary.source,
                    kb_id=primary.kb_id,
                    file_id=primary.file_id,
                    merged_from=[c.file_id or str(idx) for idx, c in enumerate(group)],
                    original_count=len(group),
                )
            )

    return merged


def _apply_token_budget(
    chunks: list[CompressedChunk],
    *,
    max_tokens: int,
) -> tuple[list[CompressedChunk], bool]:
    budget = max_tokens
    selected: list[CompressedChunk] = []
    used_tokens = 0

    sorted_chunks = sorted(chunks, key=lambda c: c.score, reverse=True)

    for chunk in sorted_chunks:
        needed = estimate_tokens(chunk.content)
        if used_tokens + needed > budget:
            continue
        selected.append(chunk)
        used_tokens += needed

    truncated = len(selected) < len(sorted_chunks)
    return selected, truncated


def _limit_per_source(
    chunks: list[CompressedChunk],
    *,
    max_per_source: int = 3,
) -> list[CompressedChunk]:
    if max_per_source <= 0:
        return chunks

    counts: dict[str, int] = {}
    out: list[CompressedChunk] = []

    sorted_chunks = sorted(chunks, key=lambda c: c.score, reverse=True)
    for c in sorted_chunks:
        key = c.file_id or c.source or "__none__"
        cur = counts.get(key, 0)
        if cur >= max_per_source:
            continue
        counts[key] = cur + 1
        out.append(c)
    return out


async def compress_search_results(
    results: list[Any],
    *,
    max_tokens: int = 4000,
    max_per_source: int = 3,
    similarity_threshold: float = 0.85,
    enable_merge: bool = True,
) -> tuple[list[CompressedChunk], CompressionReport]:
    input_chunks = len(results)
    input_tokens = 0

    compressed: list[CompressedChunk] = []
    for r in results:
        content = getattr(r, "content", "") or ""
        score = getattr(r, "final_score", None) or getattr(r, "rrf_score", None) or getattr(r, "dense_score", None) or 0.0
        compressed.append(
            CompressedChunk(
                content=content,
                score=float(score),
                source=getattr(r, "source", None),
                kb_id=getattr(r, "kb_id", None),
                file_id=getattr(r, "file_id", None),
            )
        )
        input_tokens += estimate_tokens(content)

    compressed = _dedupe_by_hash(compressed)

    if enable_merge:
        compressed = _merge_similar(compressed, similarity_threshold=similarity_threshold)

    merged_groups = 0
    for c in compressed:
        if c.original_count > 1:
            merged_groups += 1

    compressed = _limit_per_source(compressed, max_per_source=max_per_source)

    compressed, truncated = _apply_token_budget(compressed, max_tokens=max_tokens)

    output_tokens = sum(estimate_tokens(c.content) for c in compressed)
    output_chunks = len(compressed)

    ratio = 1.0 - (output_tokens / input_tokens) if input_tokens > 0 else 0.0

    report = CompressionReport(
        input_chunks=input_chunks,
        output_chunks=output_chunks,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        compression_ratio=round(ratio, 4),
        merged_groups=merged_groups,
        truncated=truncated,
    )

    return compressed, report
