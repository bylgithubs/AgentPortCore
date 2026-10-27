from __future__ import annotations

import re
from typing import Any

from agentportcore.engine.domain.ports.chunker import TextChunk

_BULLET_PATTERNS: list[list[str]] = [
    [
        r"第[零一二三四五六七八九十百0-9]+(分?编|部分)",
        r"第[零一二三四五六七八九十百0-9]+章",
        r"第[零一二三四五六七八九十百0-9]+节",
        r"第[零一二三四五六七八九十百0-9]+条",
        r"[\(（][零一二三四五六七八九十百]+[\)）]",
    ],
    [
        r"第[0-9]+章",
        r"第[0-9]+节",
        r"[0-9]{1,2}[\.、 ]",
        r"[0-9]{1,2}\.[0-9]{1,2}[^a-zA-Z/%~-]",
        r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{1,2}",
    ],
    [
        r"第[零一二三四五六七八九十百0-9]+章",
        r"第[零一二三四五六七八九十百0-9]+节",
        r"[零一二三四五六七八九十百]+[ 、]",
        r"[\(（][零一二三四五六七八九十百]+[\)）]",
        r"[\(（][0-9]{1,2}[\)）]",
    ],
    [
        r"PART (ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN)",
        r"Chapter (I+V?|VI*|XI|IX|X)",
        r"Section [0-9]+",
        r"Article [0-9]+",
    ],
    [
        r"^#{1,6}[ ]",
    ],
]


def _count_tokens(text: str) -> int:
    if not text:
        return 0
    parts = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", text)
    return max(1, len(parts)) if text.strip() else 0


def _hard_split(text: str, max_tokens: int) -> list[str]:
    if not text.strip():
        return []
    token_iter = list(re.finditer(r"[A-Za-z0-9_]+|[一-鿿]", text))
    if not token_iter:
        return [text.strip()]
    if len(token_iter) <= max_tokens:
        return [text.strip()]

    result: list[str] = []
    start = 0
    n = len(token_iter)
    while start < n:
        end = min(start + max_tokens, n)
        span_start = token_iter[start].start()
        span_end = token_iter[end - 1].end()
        result.append(text[span_start:span_end].strip())
        start = end
    return result


def _classify_bullet(lines: list[str]) -> int:
    for cat, patterns in enumerate(_BULLET_PATTERNS):
        hits = 0
        for p in patterns:
            compiled = re.compile(p)
            for line in lines:
                if compiled.match(line.strip()):
                    hits += 1
                    if hits >= 2:
                        return cat
    return -1


def _split_by_bullet_category(text: str, category: int) -> list[str]:
    if category < 0 or category >= len(_BULLET_PATTERNS):
        return [text] if text.strip() else []

    patterns = _BULLET_PATTERNS[category]
    combined = "|".join(f"(?:{p})" for p in patterns)
    try:
        regex = re.compile(combined)
    except re.error:
        return [text] if text.strip() else []

    sections: list[str] = []
    current_lines: list[str] = []
    for line in text.splitlines():
        if regex.match(line.strip()):
            if current_lines:
                sections.append("\n".join(current_lines).strip())
                current_lines = []
            current_lines.append(line)
        else:
            current_lines.append(line)
    if current_lines:
        sections.append("\n".join(current_lines).strip())

    return [s for s in sections if s]


def _naive_merge(sections: list[str], chunk_token_num: int, overlap: int = 0) -> list[str]:
    merged: list[str] = []
    current: list[str] = []
    current_tokens = 0

    for section in sections:
        section_tokens = _count_tokens(section)
        if current and current_tokens + section_tokens > chunk_token_num:
            merged.append("\n".join(current))
            current = []
            current_tokens = 0
        current.append(section)
        current_tokens += section_tokens

    if current:
        merged.append("\n".join(current))

    result: list[str] = []
    for m in merged:
        if _count_tokens(m) > chunk_token_num * 1.5:
            result.extend(_hard_split(m, chunk_token_num))
        else:
            result.append(m.strip())

    if overlap > 0 and len(result) > 1:
        overlapped: list[str] = [result[0]]
        for i in range(1, len(result)):
            prev_last = result[i - 1][-overlap:] if overlap < len(result[i - 1]) else result[i - 1]
            overlapped.append(prev_last + result[i])
        result = overlapped

    return [r for r in result if r]


def _split_by_paragraphs(text: str) -> list[str]:
    parts = re.split(r"\n\s*\n", text.strip())
    return [p.strip() for p in parts if p.strip()]


def _split_by_sentences(text: str) -> list[str]:
    sentences = re.split(r"(?<=[。！？.!?])\s*", text)
    return [s.strip() for s in sentences if s.strip()]


class RagflowSemanticChunker:
    strategy_name = "ragflow_semantic"

    async def chunk(self, text: str, *, config: dict[str, Any] | None = None) -> list[TextChunk]:
        cfg = config or {}
        chunk_token_num = int(cfg.get("chunk_token_num", 512))
        overlap = int(cfg.get("overlap", 0))

        if not text or not text.strip():
            return []

        sections = _split_by_paragraphs(text)
        if not sections:
            return []

        lines_sample = text.splitlines()[:200]
        bullet_cat = _classify_bullet(lines_sample)

        if bullet_cat >= 0:
            full_text = text.strip()
            initial_split = _split_by_bullet_category(full_text, bullet_cat)
            if len(initial_split) >= 2:
                sections = initial_split
            else:
                sections = _split_by_paragraphs(text)

        merged = _naive_merge(sections, chunk_token_num=chunk_token_num, overlap=overlap)

        final_chunks: list[TextChunk] = []
        for idx, content in enumerate(merged):
            final_chunks.append(
                TextChunk(
                    content=content,
                    chunk_index=idx,
                    metadata={
                        "strategy": "ragflow_semantic",
                        "token_count": _count_tokens(content),
                        "bullet_category": bullet_cat,
                    },
                )
            )

        return final_chunks
