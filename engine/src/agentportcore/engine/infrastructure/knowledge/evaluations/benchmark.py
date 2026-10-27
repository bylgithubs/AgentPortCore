from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any


@dataclass
class BenchmarkQA:
    id: str
    query: str
    answer: str
    context_chunk_ids: list[str] = field(default_factory=list)
    source_file_id: str = ""
    difficulty: str = "medium"
    metadata: dict[str, Any] = field(default_factory=dict)


def _generate_factual_questions(text: str) -> list[tuple[str, str]]:
    questions: list[tuple[str, str]] = []
    sentences = [s.strip() for s in text.replace("。", "。\n").replace(".", ".\n").split("\n") if s.strip()]

    for sent in sentences:
        if len(sent) < 15 or len(sent) > 500:
            continue

        import re

        numbers = re.findall(r"(\d+[\.\d]*[％%元年月天小时分钟秒千米公里斤吨])", sent)
        if numbers:
            for num in numbers[:1]:
                q = sent.replace(num, "___")
                if "___" in q:
                    questions.append((q, sent))
            continue

        cn_names = re.findall(r"[\u4e00-\u9fff]{2,6}(?:公司|机构|组织|部门|项目|产品|技术|系统|模型|算法)", sent)
        if cn_names:
            for name in cn_names[:1]:
                q = sent.replace(name, "___")
                if "___" in q:
                    questions.append((q, sent))

    return questions[:5]


def _generate_list_questions(text: str) -> list[tuple[str, str]]:
    questions: list[tuple[str, str]] = []

    import re

    list_patterns = [
        r"(?:包括|包含|主要有|有|分为|由)[：:]?\s*([^。！？.!?]+)",
        r"([：:]\s*\d+[\.、])",
        r"([：:]\s*[-*])",
    ]

    for pattern in list_patterns:
        matches = re.finditer(pattern, text)
        for m in matches:
            start = max(0, m.start() - 30)
            end = min(len(text), m.end() + 200)
            snippet = text[start:end]
            if len(snippet) > 50:
                questions.append((f"请列出以下内容的相关条目：{snippet[:80]}...", snippet))

    return questions[:3]


async def generate_benchmark_from_kb(
    kb_id: str,
    *,
    max_questions: int = 50,
    seed: int = 42,
) -> list[BenchmarkQA]:
    import uuid

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk as ChunkModel
    from sqlalchemy import select

    random.seed(seed)

    async with db_manager.read_session() as db:
        r = await db.execute(
            select(ChunkModel).where(ChunkModel.kb_id == kb_id, ChunkModel.is_deleted.is_(False)).limit(500)
        )
        chunks = r.scalars().all()

    if not chunks:
        return []

    candidates: list[tuple[ChunkModel, str, str]] = []

    for chunk in chunks:
        content = chunk.content or ""
        if len(content) < 30:
            continue

        factual = _generate_factual_questions(content)
        for q, ans in factual:
            candidates.append((chunk, q, ans))

        list_qs = _generate_list_questions(content)
        for q, ans in list_qs:
            candidates.append((chunk, q, ans))

    random.shuffle(candidates)
    selected = candidates[:max_questions]

    benchmark: list[BenchmarkQA] = []
    for chunk, query, answer in selected:
        benchmark.append(
            BenchmarkQA(
                id=f"qa_{uuid.uuid4().hex[:10]}",
                query=query,
                answer=answer,
                context_chunk_ids=[str(chunk.id)],
                source_file_id=chunk.file_id or "",
                difficulty="medium" if "___" not in query else "easy",
                metadata={
                    "chunk_index": chunk.chunk_index,
                    "kb_id": kb_id,
                },
            )
        )

    return benchmark


def benchmark_to_test_cases(benchmark: list[BenchmarkQA], kb_id: str) -> list[Any]:
    from agentportcore.engine.infrastructure.knowledge.evaluations import RelevanceTestCase

    cases: list[RelevanceTestCase] = []
    for b in benchmark:
        cases.append(
            RelevanceTestCase(
                query=b.query,
                kb_ids=[kb_id],
                expected_chunk_ids=b.context_chunk_ids,
            )
        )
    return cases
