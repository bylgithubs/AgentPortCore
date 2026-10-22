from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

if __name__ != "__main__":
    from agentportcore.engine.domain.ports.knowledge_base import SearchResult


@dataclass
class ContextSummary:
    file_id: str | None
    kb_id: str | None
    total_chunks: int = 0
    compressed_chunks: int = 0
    original_chars: int = 0
    compressed_chars: int = 0
    chunks: list[dict[str, Any]] = field(default_factory=list)


def _char_sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    la, lb = len(a), len(b)
    if la == 0 or lb == 0:
        return 0.0
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    prev = [0] * (lb + 1)
    curr = [0] * (lb + 1)
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            if a[i - 1] == b[j - 1]:
                curr[j] = prev[j - 1] + 1
            else:
                curr[j] = max(prev[j], curr[j - 1])
        prev, curr = curr, prev
    lcs = prev[lb]
    return (2.0 * lcs) / (la + lb)


def _split_sentences(text: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[。！？.!?;；])\s+", normalized)
    return [p.strip() for p in parts if p.strip()]


def _extract_key_sentences(content: str, max_sentences: int = 3, max_chars: int = 400) -> str:
    sentences = _split_sentences(content)
    if len(sentences) <= max_sentences:
        result = " ".join(sentences)
        if len(result) > max_chars:
            result = result[:max_chars] + "..."
        return result

    first = sentences[0]
    scored: list[tuple[float, str]] = []
    mid = len(sentences) // 2
    for i, s in enumerate(sentences):
        if i == 0:
            continue
        score = 0.0
        score += min(len(s) / 80.0, 2.0)
        if i == mid:
            score += 0.5
        if re.search(r"[。！？.!?]", s):
            score += 0.3
        if re.search(r"[\u4e00-\u9fff]", s):
            score += 0.2
        scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    top = [first] + [s for _, s in scored[: max_sentences - 1]]
    result = " ".join(top)
    if len(result) > max_chars:
        result = result[:max_chars] + "..."
    return result


def deduplicate_results(
    results: list[Any],
    *,
    similarity_threshold: float = 0.85,
) -> list[Any]:
    if not results:
        return results

    kept: list[Any] = []
    seen_contents: list[str] = []

    for r in results:
        content = getattr(r, "content", "") or ""
        if not content:
            kept.append(r)
            continue

        is_dup = False
        content_prefix = content[:200]
        for seen in seen_contents:
            if _char_sim(content_prefix, seen[:200]) >= similarity_threshold:
                is_dup = True
                break

        if not is_dup:
            kept.append(r)
            seen_contents.append(content)

    return kept


def compact_context(
    results: list[Any],
    *,
    max_sentences_per_chunk: int = 3,
    max_chars_per_chunk: int = 400,
    group_by_file: bool = True,
    deduplicate: bool = True,
) -> tuple[list[Any], dict[str, Any]]:
    stats: dict[str, Any] = {
        "original_count": len(results),
        "deduplicated_count": len(results),
        "compacted_count": len(results),
        "total_compression_ratio": 1.0,
        "per_file": [],
    }

    if deduplicate:
        before = len(results)
        results = deduplicate_results(results)
        stats["deduplicated_count"] = len(results)
        if len(results) < before:
            stats["dedup_removed"] = before - len(results)

    if not results:
        return results, stats

    original_chars = sum(len(getattr(r, "content", "") or "") for r in results)

    if group_by_file:
        from collections import defaultdict

        file_groups: dict[str, list[Any]] = defaultdict(list)
        for r in results:
            fid = getattr(r, "file_id", None) or "_no_file"
            file_groups[fid].append(r)

        summaries: list[ContextSummary] = []
        compacted_results: list[Any] = []

        for fid, group in file_groups.items():
            kb_id = getattr(group[0], "kb_id", None)
            file_summary = ContextSummary(
                file_id=fid if fid != "_no_file" else None,
                kb_id=kb_id,
                total_chunks=len(group),
            )
            for r in group:
                original = getattr(r, "content", "") or ""
                key = _extract_key_sentences(
                    original,
                    max_sentences=max_sentences_per_chunk,
                    max_chars=max_chars_per_chunk,
                )
                file_summary.original_chars += len(original)
                file_summary.compressed_chars += len(key)
                file_summary.compressed_chunks += 1

                meta = getattr(r, "metadata", None) or {}
                if isinstance(meta, dict):
                    meta["_original_content"] = original
                    meta["_compacted"] = True
                    meta["_compression_ratio"] = round(
                        len(key) / max(len(original), 1), 3
                    )

                compacted_results.append(r)

            summaries.append(file_summary)

        stats["per_file"] = [
            {
                "file_id": s.file_id,
                "kb_id": s.kb_id,
                "chunks": s.compressed_chunks,
                "original_chars": s.original_chars,
                "compressed_chars": s.compressed_chars,
                "compression_ratio": round(
                    s.compressed_chars / max(s.original_chars, 1), 3
                ),
            }
            for s in summaries
        ]
        stats["compacted_count"] = len(compacted_results)
    else:
        compacted_results = []
        for r in results:
            original = getattr(r, "content", "") or ""
            key = _extract_key_sentences(
                original,
                max_sentences=max_sentences_per_chunk,
                max_chars=max_chars_per_chunk,
            )
            meta = getattr(r, "metadata", None) or {}
            if isinstance(meta, dict):
                meta["_original_content"] = original
                meta["_compacted"] = True
                meta["_compression_ratio"] = round(
                    len(key) / max(len(original), 1), 3
                )
            compacted_results.append(r)

    total_compacted = sum(
        1 for r in compacted_results if (getattr(r, "metadata", None) or {}).get("_compacted")
    )
    compacted_chars = sum(
        (getattr(r, "metadata", None) or {}).get("_original_content_len", 0) or len(getattr(r, "content", "") or "")
        for r in compacted_results
    )
    if original_chars > 0:
        stats["total_compression_ratio"] = round(compacted_chars / original_chars, 3)

    return compacted_results, stats