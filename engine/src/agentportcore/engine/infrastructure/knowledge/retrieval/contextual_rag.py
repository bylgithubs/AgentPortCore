from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.domain.ports.knowledge_base import SearchResult
from loguru import logger


@dataclass
class SentenceWindowConfig:
    sentences_before: int = 3
    sentences_after: int = 3
    min_window_chars: int = 50
    max_window_chars: int = 2000


@dataclass
class AutoMergingConfig:
    group_by: str = "file_id"
    max_groups: int = 5
    min_chunks_per_group: int = 2
    similarity_threshold: float = 0.6


@dataclass
class MergedChunk:
    merged_content: str
    source_chunks: list[str] = field(default_factory=list)
    file_id: str | None = None
    kb_id: str | None = None
    avg_score: float = 0.0
    best_score: float = 0.0


_SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[.!?。！？])\s+")


def _split_sentences(text: str) -> list[str]:
    if not text:
        return []
    raw = _SENTENCE_SPLIT_PATTERN.split(text)
    return [s.strip() for s in raw if s.strip()]


def _join_sentences(sentences: list[str]) -> str:
    return " ".join(sentences)


def build_sentence_windows(
    hit_sentences: list[SearchResult],
    config: SentenceWindowConfig | None = None,
) -> list[SearchResult]:
    if config is None:
        config = SentenceWindowConfig()

    if not hit_sentences:
        return hit_sentences

    expanded: list[SearchResult] = []

    for hit in hit_sentences:
        sentences = _split_sentences(hit.content)
        if len(sentences) <= 1:
            expanded.append(hit)
            continue

        best_idx = _find_most_relevant_sentence(sentences, hit)
        start = max(0, best_idx - config.sentences_before)
        end = min(len(sentences), best_idx + config.sentences_after + 1)

        window = _join_sentences(sentences[start:end])

        if len(window) < config.min_window_chars:
            window = hit.content

        if len(window) > config.max_window_chars:
            truncated = _join_sentences(sentences[: config.max_window_chars // 30])
            if len(truncated) >= config.min_window_chars:
                window = truncated

        if window != hit.content:
            expanded.append(
                SearchResult(
                    chunk_id=hit.chunk_id,
                    content=window,
                    kb_id=hit.kb_id,
                    uid=hit.uid,
                    file_id=hit.file_id,
                    metadata={**(hit.metadata or {}), "sentence_window": True, "center_idx": best_idx},
                    dense_score=hit.dense_score,
                    sparse_score=hit.sparse_score,
                    graph_score=hit.graph_score,
                    trgm_score=hit.trgm_score,
                    rrf_score=hit.rrf_score,
                    final_score=hit.final_score,
                    source=f"{hit.source}_sentence_window",
                )
            )
        else:
            expanded.append(hit)

    return expanded


def _find_most_relevant_sentence(sentences: list[str], hit: SearchResult) -> int:
    if hit.rrf_score is not None and hit.rrf_score > 0:
        return 0
    if not sentences:
        return 0
    return 0


def auto_merge_results(
    results: list[SearchResult],
    config: AutoMergingConfig | None = None,
) -> tuple[list[SearchResult], list[MergedChunk]]:
    if config is None:
        config = AutoMergingConfig()

    if len(results) <= config.min_chunks_per_group:
        return results, []

    groups: dict[str, list[SearchResult]] = {}
    for r in results:
        key = getattr(r, config.group_by, None) or r.file_id or r.kb_id or "__default__"
        groups.setdefault(str(key), []).append(r)

    merged_output: list[SearchResult] = []
    merged_chunks: list[MergedChunk] = []

    ordered_keys = sorted(groups.keys(), key=lambda k: len(groups[k]), reverse=True)

    for key in ordered_keys[: config.max_groups]:
        group = groups[key]
        if len(group) < config.min_chunks_per_group:
            merged_output.extend(group)
            continue

        group.sort(key=lambda r: r.final_score or 0.0, reverse=True)

        chunks_text: list[str] = []
        source_ids: list[str] = []
        total_score = 0.0
        best_score = 0.0

        for r in group:
            score = r.final_score or r.rrf_score or 0.0
            total_score += score
            if score > best_score:
                best_score = score
            if r.content and r.content not in chunks_text:
                chunks_text.append(r.content)
                source_ids.append(r.chunk_id)

        merged_content = "\n\n---\n\n".join(chunks_text[:3])

        merged_chunk = MergedChunk(
            merged_content=merged_content,
            source_chunks=source_ids,
            file_id=group[0].file_id,
            kb_id=group[0].kb_id,
            avg_score=total_score / len(group),
            best_score=best_score,
        )
        merged_chunks.append(merged_chunk)

        merged_result = SearchResult(
            chunk_id=f"merged_{key}",
            content=merged_content,
            kb_id=group[0].kb_id,
            uid=group[0].uid,
            file_id=group[0].file_id,
            metadata={
                **(group[0].metadata or {}),
                "auto_merged": True,
                "source_chunk_count": len(group),
                "source_chunk_ids": source_ids,
            },
            dense_score=max((r.dense_score or 0.0) for r in group) if any(r.dense_score is not None for r in group) else None,
            sparse_score=max((r.sparse_score or 0.0) for r in group) if any(r.sparse_score is not None for r in group) else None,
            graph_score=max((r.graph_score or 0.0) for r in group) if any(r.graph_score is not None for r in group) else None,
            rrf_score=max((r.rrf_score or 0.0) for r in group) if any(r.rrf_score is not None for r in group) else None,
            final_score=best_score * 1.05,
            source=f"auto_merged_from_{config.group_by}",
        )
        merged_output.append(merged_result)

    for key in ordered_keys[config.max_groups :]:
        merged_output.extend(groups[key])

    return merged_output, merged_chunks