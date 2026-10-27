from __future__ import annotations

import asyncio
import time
from typing import Any

from agentportcore.engine.domain.ports.reranker import RerankerPort, RerankHit
from agentportcore.engine.infrastructure.observability.otel_tracer import traced
from loguru import logger

_RERANKER_MAX_CONCURRENCY = 4
_RERANKER_MAX_LATENCY_MS = 1000


class LocalBgeReranker(RerankerPort):
    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3") -> None:
        self._model_name = model_name
        self._model: Any = None
        self._tokenizer: Any = None
        self._available: bool | None = None
        self._lock = asyncio.Semaphore(_RERANKER_MAX_CONCURRENCY)

    async def _ensure_loaded(self) -> bool:
        if self._available is not None:
            return self._available

        try:
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(self._model_name)
            self._model = AutoModelForSequenceClassification.from_pretrained(self._model_name)
            self._model.eval()
            self._available = True
            logger.info(f"bge reranker loaded: {self._model_name}")
            return True
        except Exception as exc:
            logger.warning(f"bge reranker not available ({exc}), will skip reranking")
            self._available = False
            return False

    def _fallback(self, candidates: list[dict[str, Any]], top_k: int) -> list[RerankHit]:
        return [
            RerankHit(
                chunk_id=c.get("chunk_id", ""),
                content=c.get("content", ""),
                metadata=c.get("metadata", {}),
                final_score=c.get("rrf_score", c.get("dense_score", 0.0)),
                dense_score=c.get("dense_score"),
                sparse_score=c.get("sparse_score"),
                rrf_score=c.get("rrf_score"),
                file_id=c.get("file_id"),
            )
            for c in candidates[:top_k]
        ]

    @traced("reranker.local_bge", attr_keys=("query", "top_k",))
    async def rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        *,
        top_k: int = 10,
    ) -> list[RerankHit]:
        if not candidates:
            return []

        if not await self._ensure_loaded():
            return self._fallback(candidates, top_k)

        async with self._lock:
            start = time.perf_counter()
            fallback = False
            try:
                import torch

                pairs = [[query, c.get("content", "")] for c in candidates]
                inputs = self._tokenizer(
                    pairs,
                    padding=True,
                    truncation=True,
                    max_length=8192,
                    return_tensors="pt",
                )
                with torch.no_grad():
                    logits = self._model(**inputs).logits.squeeze(-1)
                scores = torch.sigmoid(logits).tolist()
            except Exception as exc:
                logger.warning(f"bge reranker inference failed: {exc}")
                fallback = True

        elapsed_ms = (time.perf_counter() - start) * 1000
        if fallback or elapsed_ms > _RERANKER_MAX_LATENCY_MS:
            if elapsed_ms > _RERANKER_MAX_LATENCY_MS:
                logger.warning(
                    f"bge reranker exceeded latency budget ({elapsed_ms:.0f}ms > {_RERANKER_MAX_LATENCY_MS}ms)"
                )
            return self._fallback(candidates, top_k)

        ranked = sorted(zip(candidates, scores, strict=False), key=lambda x: x[1], reverse=True)

        results: list[RerankHit] = []
        for c, score in ranked[:top_k]:
            results.append(
                RerankHit(
                    chunk_id=c.get("chunk_id", ""),
                    content=c.get("content", ""),
                    metadata=c.get("metadata", {}),
                    final_score=float(score),
                    dense_score=c.get("dense_score"),
                    sparse_score=c.get("sparse_score"),
                    rrf_score=c.get("rrf_score"),
                    file_id=c.get("file_id"),
                )
            )
        return results


class CohereReranker(RerankerPort):
    def __init__(self, api_key: str, model: str = "rerank-v3.5") -> None:
        self._api_key = api_key
        self._model = model

    def _fallback(self, candidates: list[dict[str, Any]], top_k: int) -> list[RerankHit]:
        return [
            RerankHit(
                chunk_id=c.get("chunk_id", ""),
                content=c.get("content", ""),
                metadata=c.get("metadata", {}),
                final_score=c.get("rrf_score", c.get("dense_score", 0.0)),
                dense_score=c.get("dense_score"),
                sparse_score=c.get("sparse_score"),
                rrf_score=c.get("rrf_score"),
                file_id=c.get("file_id"),
            )
            for c in candidates[:top_k]
        ]

    @traced("reranker.cohere", attr_keys=("query", "top_k",))
    async def rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        *,
        top_k: int = 10,
    ) -> list[RerankHit]:
        if not candidates:
            return []

        import httpx

        texts = [c.get("content", "") for c in candidates]
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.post(
                    "https://api.cohere.com/v2/rerank",
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self._model,
                        "query": query,
                        "documents": texts,
                        "top_n": top_k,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                results_data = data.get("results", [])
            except Exception as exc:
                logger.warning(f"cohere reranker failed: {exc}")
                return self._fallback(candidates, top_k)

        indexed: list[tuple[int, float]] = []
        for r in results_data:
            idx = r.get("index", -1)
            score = r.get("relevance_score", 0.0)
            indexed.append((idx, score))
        indexed.sort(key=lambda x: x[1], reverse=True)

        return [
            RerankHit(
                chunk_id=candidates[idx].get("chunk_id", ""),
                content=candidates[idx].get("content", ""),
                metadata=candidates[idx].get("metadata", {}),
                final_score=float(score),
                dense_score=candidates[idx].get("dense_score"),
                sparse_score=candidates[idx].get("sparse_score"),
                rrf_score=candidates[idx].get("rrf_score"),
                file_id=candidates[idx].get("file_id"),
            )
            for idx, score in indexed
        ]


class FallbackReranker(RerankerPort):
    @traced("reranker.fallback", attr_keys=("query", "top_k",))
    async def rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        *,
        top_k: int = 10,
    ) -> list[RerankHit]:
        return [
            RerankHit(
                chunk_id=c.get("chunk_id", ""),
                content=c.get("content", ""),
                metadata=c.get("metadata", {}),
                final_score=c.get("rrf_score", c.get("dense_score", 0.0)),
                dense_score=c.get("dense_score"),
                sparse_score=c.get("sparse_score"),
                rrf_score=c.get("rrf_score"),
                file_id=c.get("file_id"),
            )
            for c in candidates[:top_k]
        ]


class _RerankCircuitWrapper(RerankerPort):
    def __init__(
        self,
        inner: RerankerPort,
        *,
        failure_threshold: int = 3,
        recovery_timeout: float = 30.0,
        half_open_calls: int = 1,
    ) -> None:
        self._inner = inner
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._half_open_calls = half_open_calls
        self._state = "CLOSED"
        self._failure_count = 0
        self._last_failure = 0.0
        self._half_open_inflight = 0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> str:
        if self._state == "OPEN":
            if time.monotonic() - self._last_failure > self._recovery_timeout:
                self._state = "HALF_OPEN"
                self._half_open_inflight = 0
        return self._state

    async def rerank(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        *,
        top_k: int = 10,
    ) -> list[RerankHit]:
        st = self.state
        if st == "OPEN":
            logger.warning(f"reranker circuit OPEN — bypassing rerank for {len(candidates)} candidates")
            return _fallback_hits(candidates, top_k)
        if st == "HALF_OPEN":
            async with self._lock:
                if self._half_open_inflight >= self._half_open_calls:
                    return _fallback_hits(candidates, top_k)
                self._half_open_inflight += 1

        try:
            result = await self._inner.rerank(query, candidates, top_k=top_k)
        except Exception as exc:
            async with self._lock:
                self._failure_count += 1
                self._last_failure = time.monotonic()
                if self._state == "HALF_OPEN":
                    self._state = "OPEN"
                elif self._failure_count >= self._failure_threshold:
                    self._state = "OPEN"
                    logger.warning(f"reranker circuit OPEN after {self._failure_count} failures: {exc}")
            return _fallback_hits(candidates, top_k)

        async with self._lock:
            if self._state == "HALF_OPEN":
                self._state = "CLOSED"
                self._failure_count = 0
                logger.info("reranker circuit CLOSED (recovered)")
            else:
                self._failure_count = max(0, self._failure_count - 1)
        return result


def _fallback_hits(candidates: list[dict[str, Any]], top_k: int) -> list[RerankHit]:
    return [
        RerankHit(
            chunk_id=c.get("chunk_id", ""),
            content=c.get("content", ""),
            metadata=c.get("metadata", {}),
            final_score=c.get("rrf_score", c.get("dense_score", 0.0)),
            dense_score=c.get("dense_score"),
            sparse_score=c.get("sparse_score"),
            rrf_score=c.get("rrf_score"),
            file_id=c.get("file_id"),
        )
        for c in candidates[:top_k]
    ]


_reranker_backends: dict[str, RerankerPort] = {}
_reranker_circuits: dict[str, _RerankCircuitWrapper] = {}


def _create_reranker_backend(name: str) -> RerankerPort:
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()

    if name == "none":
        return FallbackReranker()

    if name == "cohere":
        cohere_key = s.llm_providers.get("cohere") if hasattr(s, "llm_providers") else None
        api_key = cohere_key.get_plain_api_key() if hasattr(cohere_key, "get_plain_api_key") else None
        if not api_key:
            logger.warning("cohere reranker selected but no API key configured, falling back to bge_local")
            return LocalBgeReranker()
        model = getattr(s, "cohere_reranker_model", "rerank-v3.5")
        return CohereReranker(api_key=api_key, model=model)

    return LocalBgeReranker()


def get_reranker_backend(backend_name: str | None = None) -> RerankerPort:
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    name = backend_name or getattr(s, "knowledge_reranker_backend", "bge_local") or "bge_local"

    if name not in _reranker_backends:
        backend = _create_reranker_backend(name)
        if isinstance(backend, FallbackReranker):
            _reranker_backends[name] = backend
        else:
            _reranker_backends[name] = _RerankCircuitWrapper(backend)
            _reranker_circuits[name] = _reranker_backends[name]  # type: ignore[assignment]
    return _reranker_backends[name]


def invalidate_reranker_backends() -> None:
    global _reranker_backends, _reranker_circuits
    _reranker_backends = {}
    _reranker_circuits = {}


def reranker_circuit_states() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, wrapper in _reranker_circuits.items():
        out[name] = {
            "state": wrapper.state,
            "failure_count": wrapper._failure_count,
            "last_failure_ts": wrapper._last_failure or None,
        }
    return out
