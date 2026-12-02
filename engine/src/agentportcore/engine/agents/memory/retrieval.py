from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from loguru import logger


@dataclass
class RetrievalResult:
    id: str
    content: str
    score: float
    memory_type: str
    extra: dict[str, Any] | None = None


class HybridRetriever:
    """混合检索器：PG 全文检索(BM25) + pgvector 向量召回 + RRF 融合 + LLM Rerank + CRAG。

    统一面向 agent_memory_entries / agent_procedural_entries /
    episodic_memory_entries 三张表，按 memory_type 分发。
    """

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def retrieve(
        self,
        query: str,
        *,
        memory_types: list[str] | None = None,
        top_k: int | None = None,
        vector_top_k: int | None = None,
        text_top_k: int | None = None,
        rrf_k: int | None = None,
        similarity_threshold: float | None = None,
    ) -> list[RetrievalResult]:
        """执行混合检索并返回融合结果。"""
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        vector_top_k = vector_top_k or settings.memory_retrieval_vector_top_k
        text_top_k = text_top_k or settings.memory_retrieval_text_top_k
        final_top_k = top_k or settings.memory_retrieval_final_top_k
        rrf_k = rrf_k or settings.memory_retrieval_rrf_k
        similarity_threshold = (
            similarity_threshold
            if similarity_threshold is not None
            else settings.memory_retrieval_similarity_threshold
        )

        types = memory_types or ["semantic", "episodic", "procedural"]

        return await self._retrieve_with_crag(
            query=query,
            types=types,
            vector_top_k=vector_top_k,
            text_top_k=text_top_k,
            final_top_k=final_top_k,
            rrf_k=rrf_k,
            similarity_threshold=similarity_threshold,
            _rewrite_depth=0,
        )

    async def _retrieve_with_crag(
        self,
        *,
        query: str,
        types: list[str],
        vector_top_k: int,
        text_top_k: int,
        final_top_k: int,
        rrf_k: int,
        similarity_threshold: float,
        _rewrite_depth: int = 0,
    ) -> list[RetrievalResult]:
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()

        vector_results = await self._vector_retrieve(
            query, types, vector_top_k, similarity_threshold
        )
        text_results = (
            await self._text_retrieve(query, types, text_top_k)
            if settings.memory_retrieval_hybrid_enabled
            else []
        )

        if settings.memory_retrieval_hybrid_enabled and text_results:
            fused = self._rrf_fuse(vector_results, text_results, rrf_k)
        else:
            fused = vector_results

        if not fused:
            return []

        candidate_k = min(settings.memory_rerank_candidate_k, len(fused))
        candidates = fused[:candidate_k]

        reranked = candidates
        if settings.memory_rerank_enabled:
            reranked = await self._llm_rerank(query, candidates)

        if not reranked:
            return fused[:final_top_k]

        if settings.memory_crag_enabled:
            top_score = reranked[0].score
            if (
                top_score < settings.memory_crag_low_confidence_threshold
                and _rewrite_depth < settings.memory_crag_max_rewrites
            ):
                rewritten = await self._rewrite_query(query)
                if rewritten and rewritten != query:
                    logger.debug(f"CRAG rewrite: '{query}' -> '{rewritten}'")
                    return await self._retrieve_with_crag(
                        query=rewritten,
                        types=types,
                        vector_top_k=vector_top_k,
                        text_top_k=text_top_k,
                        final_top_k=final_top_k,
                        rrf_k=rrf_k,
                        similarity_threshold=similarity_threshold,
                        _rewrite_depth=_rewrite_depth + 1,
                    )

        return reranked[:final_top_k]

    async def _vector_retrieve(
        self,
        query: str,
        types: list[str],
        top_k: int,
        threshold: float,
    ) -> list[RetrievalResult]:
        try:
            from agentportcore.engine.application.deps import embeddings
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            embs = await embeddings.embed([query])
            if not embs:
                return []
            qvec = [float(v) for v in embs[0]]
        except Exception as exc:
            logger.debug(f"vector retrieve embed failed: {exc}")
            return []

        results: list[RetrievalResult] = []
        try:
            from agentportcore.engine.config.settings import get_settings

            settings = get_settings()
            type_top_k = {
                "semantic": settings.memory_semantic_top_k,
                "episodic": settings.memory_episodic_top_k,
                "procedural": settings.memory_procedural_top_k,
            }
            db = db_manager
            async with db.read_session(uid=self._uid) as session:
                for mtype in types:
                    try:
                        mtop_k = type_top_k.get(mtype, top_k)
                        rows = await self._vector_query(session, mtype, qvec, mtop_k, threshold)
                        results.extend(rows)
                    except Exception as exc:
                        logger.debug(f"vector query failed for {mtype}: {exc}")
        except Exception as exc:
            logger.debug(f"vector retrieve failed: {exc}")
        return results

    async def _vector_query(
        self, session: Any, mtype: str, qvec: list[float], top_k: int, threshold: float
    ) -> list[RetrievalResult]:
        from sqlalchemy import text

        qvec_str = str(qvec)

        if mtype == "semantic":
            sql = text(
                """
                SELECT id, value AS content, 1 - (embedding <=> CAST(:qvec AS vector)) AS score
                FROM agent_memory_entries
                WHERE uid = :uid AND kind = 'semantic' AND is_archived = FALSE
                  AND embedding IS NOT NULL
                  AND (1 - (embedding <=> CAST(:qvec AS vector))) >= :threshold
                ORDER BY embedding <=> CAST(:qvec AS vector)
                LIMIT :limit
                """
            )
        elif mtype == "episodic":
            sql = text(
                """
                SELECT id, content, 1 - (embedding <=> CAST(:qvec AS vector)) AS score
                FROM episodic_memory_entries
                WHERE uid = :uid AND is_archived = FALSE
                  AND embedding IS NOT NULL
                  AND (1 - (embedding <=> CAST(:qvec AS vector))) >= :threshold
                ORDER BY embedding <=> CAST(:qvec AS vector)
                LIMIT :limit
                """
            )
        else:
            sql = text(
                """
                SELECT id, content, 1 - (embedding <=> CAST(:qvec AS vector)) AS score
                FROM agent_procedural_entries
                WHERE uid = :uid AND is_archived = FALSE
                  AND embedding IS NOT NULL
                  AND (1 - (embedding <=> CAST(:qvec AS vector))) >= :threshold
                ORDER BY embedding <=> CAST(:qvec AS vector)
                LIMIT :limit
                """
            )

        result = await session.execute(
            sql, {"qvec": qvec_str, "threshold": threshold, "limit": top_k, "uid": self._uid}
        )
        return [
            RetrievalResult(id=row["id"], content=row["content"], score=float(row["score"]), memory_type=mtype)
            for row in result.mappings().all()
        ]

    async def _text_retrieve(
        self, query: str, types: list[str], top_k: int
    ) -> list[RetrievalResult]:
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            db = db_manager
            results: list[RetrievalResult] = []
            async with db.read_session(uid=self._uid) as session:
                for mtype in types:
                    try:
                        if mtype == "semantic":
                            sql = text(
                                """
                                SELECT id, value AS content,
                                       ts_rank_cd(content_tsv, plainto_tsquery('simple', :q)) AS score
                                FROM agent_memory_entries
                                WHERE uid = :uid AND kind = 'semantic' AND is_archived = FALSE
                                  AND content_tsv @@ plainto_tsquery('simple', :q)
                                ORDER BY score DESC
                                LIMIT :limit
                                """
                            )
                        elif mtype == "episodic":
                            sql = text(
                                """
                                SELECT id, content,
                                       ts_rank_cd(content_tsv, plainto_tsquery('simple', :q)) AS score
                                FROM episodic_memory_entries
                                WHERE uid = :uid AND is_archived = FALSE
                                  AND content_tsv @@ plainto_tsquery('simple', :q)
                                ORDER BY score DESC
                                LIMIT :limit
                                """
                            )
                        else:
                            sql = text(
                                """
                                SELECT id, content,
                                       ts_rank_cd(content_tsv, plainto_tsquery('simple', :q)) AS score
                                FROM agent_procedural_entries
                                WHERE uid = :uid AND is_archived = FALSE
                                  AND content_tsv @@ plainto_tsquery('simple', :q)
                                ORDER BY score DESC
                                LIMIT :limit
                                """
                            )
                        result = await session.execute(sql, {"q": query, "limit": top_k, "uid": self._uid})
                        results.extend(
                            RetrievalResult(id=row["id"], content=row["content"], score=float(row["score"]), memory_type=mtype)
                            for row in result.mappings().all()
                        )
                    except Exception as exc:
                        logger.debug(f"text query failed for {mtype}: {exc}")
            return results
        except Exception as exc:
            logger.debug(f"text retrieve failed: {exc}")
            return []

    async def _llm_rerank(
        self, query: str, candidates: list[RetrievalResult]
    ) -> list[RetrievalResult]:
        """用现有 LLM 对候选做相关性精排，失败则降级返回原候选。"""
        if not candidates:
            return candidates
        try:
            from agentportcore.engine.application import deps
            from agentportcore.engine.config.settings import get_settings

            settings = get_settings()
            model = settings.default_llm_model
            llm = deps.llm_gateway

            lines = [f"查询: {query}\n"]
            for i, c in enumerate(candidates):
                text = (c.content or "")[:300]
                lines.append(f"[{i}] {text}")
            lines.append(
                "\n请对每条候选输出与查询的相关性分数(0-1)，严格按格式输出，每行一个，格式：序号:分数，例如 0:0.8"
            )
            prompt = "\n".join(lines)

            response = await llm.chat(
                messages=[{"role": "user", "content": prompt}],
                model=model,
                temperature=0.0,
            )

            from agentportcore.engine.agents.memory._llm_text import extract_llm_text

            scores = self._parse_rerank_scores(extract_llm_text(response), len(candidates))

            reranked = []
            for i, c in enumerate(candidates):
                relevance = scores.get(i, c.score)
                reranked.append(
                    RetrievalResult(
                        id=c.id,
                        content=c.content,
                        score=float(relevance),
                        memory_type=c.memory_type,
                        extra={**(c.extra or {}), "relevance": float(relevance)},
                    )
                )
            reranked.sort(key=lambda x: x.score, reverse=True)
            return reranked
        except Exception as exc:
            logger.debug(f"LLM rerank failed, fallback to original order: {exc}")
            return candidates

    @staticmethod
    def _parse_rerank_scores(text: str, n: int) -> dict[int, float]:
        scores: dict[int, float] = {}
        for match in re.finditer(r"(\d+)\s*[:：]\s*([01](?:\.\d+)?)", text):
            idx = int(match.group(1))
            val = float(match.group(2))
            if 0 <= idx < n:
                scores[idx] = max(0.0, min(1.0, val))
        return scores

    async def _rewrite_query(self, query: str) -> str:
        """CRAG：低置信度时用 LLM 改写查询，提取更精准的检索词。"""
        try:
            from agentportcore.engine.application import deps
            from agentportcore.engine.config.settings import get_settings

            settings = get_settings()
            model = settings.default_llm_model
            llm = deps.llm_gateway

            prompt = (
                f"请将以下查询改写为更精准的检索关键词，用空格分隔，"
                f"只输出关键词，不要解释：{query}"
            )
            response = await llm.chat(
                messages=[{"role": "user", "content": prompt}],
                model=model,
                temperature=0.0,
            )

            from agentportcore.engine.agents.memory._llm_text import extract_llm_text

            rewritten = extract_llm_text(response).strip()
            return rewritten or query
        except Exception as exc:
            logger.debug(f"CRAG query rewrite failed: {exc}")
            return query

    @staticmethod
    def _rrf_fuse(
        vector_results: list[RetrievalResult],
        text_results: list[RetrievalResult],
        k: int,
    ) -> list[RetrievalResult]:
        scores: dict[tuple[str, str], float] = {}
        entries: dict[tuple[str, str], RetrievalResult] = {}

        for rank, r in enumerate(vector_results):
            key = (r.memory_type, r.id)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
            entries[key] = r
        for rank, r in enumerate(text_results):
            key = (r.memory_type, r.id)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
            entries[key] = r

        fused = []
        for key, score in scores.items():
            entry = entries[key]
            fused.append(
                RetrievalResult(
                    id=entry.id,
                    content=entry.content,
                    score=score,
                    memory_type=entry.memory_type,
                    extra=entry.extra,
                )
            )
        fused.sort(key=lambda x: x.score, reverse=True)
        return fused
