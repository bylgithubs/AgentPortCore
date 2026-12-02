from __future__ import annotations

import asyncio
from typing import Any

from agentportcore.engine.domain.ports.embeddings import EmbeddingsPort
from loguru import logger


def _embed_sync(adapter: EmbeddingsPort, text: str, *, model: str | None = None) -> list[float]:
    loop = asyncio.new_event_loop()
    try:
        kwargs = {"model": model} if model else {}
        result = loop.run_until_complete(adapter.embed([text], **kwargs))
    finally:
        loop.close()
    return result[0] if result else []


class OpenAIEmbeddingsAdapter(EmbeddingsPort):
    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        default_model: str = "text-embedding-3-small",
    ) -> None:
        self._api_key: str | None = _unwrap_secret(api_key)
        self._base_url: str | None = _unwrap_secret(base_url)
        self._default_model = default_model
        self._client_instances: dict[str, Any] = {}

    def _get_client(self, model: str) -> Any:
        if model not in self._client_instances:
            try:
                from langchain_openai import OpenAIEmbeddings

                kwargs: dict[str, Any] = {"model": model}
                if self._api_key:
                    kwargs["api_key"] = self._api_key
                if self._base_url:
                    kwargs["base_url"] = self._base_url
                self._client_instances[model] = OpenAIEmbeddings(**kwargs)
            except ImportError:
                logger.warning("langchain_openai not installed, OpenAI embeddings unavailable")
                raise
        return self._client_instances[model]

    async def embed(
        self,
        texts: list[str],
        *,
        model: str = "text-embedding-3-small",
    ) -> list[list[float]]:
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

        span = tracer.start_span(
            "embeddings.embed",
            attributes={"backend": "openai", "model": model, "batch_size": len(texts)},
        )
        try:
            client = self._get_client(model)
            result = await client.aembed_documents(texts)
            span.set_attribute("result_count", len(result))
            return result
        except Exception as exc:
            span.record_exception(exc)
            raise
        finally:
            tracer.end_span(span)

    def embed_query(self, text: str, *, model: str | None = None) -> list[float]:
        return _embed_sync(self, text, model=model)


def _unwrap_secret(val):
    if hasattr(val, "get_secret_value"):
        return val.get_secret_value()
    return val


class DashScopeEmbeddingsAdapter(EmbeddingsPort):
    _API_URL = "https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding"
    _SUPPORTED_MODELS = {"text-embedding-v2", "text-embedding-v3", "text-embedding-v4", "text-embedding-v1"}

    def __init__(
        self,
        *,
        api_key: str | None = None,
        default_model: str = "text-embedding-v3",
        default_dim: int = 1024,
    ) -> None:
        self._api_key: str | None = _unwrap_secret(api_key)
        self._default_model = default_model
        self._default_dim = default_dim

    def _resolve_model(self, model: str | None) -> str:
        if model and model in self._SUPPORTED_MODELS:
            return model
        if model and model.startswith("text-embedding-"):
            logger.warning(
                f"DashScope: model '{model}' is OpenAI-style, falling back to '{self._default_model}'"
            )
        return self._default_model

    async def embed(
        self,
        texts: list[str],
        *,
        model: str = "text-embedding-v3",
    ) -> list[list[float]]:
        import httpx
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

        resolved = self._resolve_model(model)
        span = tracer.start_span(
            "embeddings.embed",
            attributes={"backend": "dashscope", "model": resolved, "batch_size": len(texts)},
        )
        try:
            if not self._api_key:
                import os

                self._api_key = os.environ.get("DASHSCOPE_API_KEY")

            if not self._api_key:
                raise RuntimeError("DASHSCOPE_API_KEY not configured")

            results: list[list[float]] = []
            async with httpx.AsyncClient(timeout=60.0) as client:
                batch_size = 25
                for i in range(0, len(texts), batch_size):
                    batch = texts[i : i + batch_size]
                    resp = await client.post(
                        self._API_URL,
                        headers={
                            "Authorization": f"Bearer {self._api_key}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "model": resolved,
                            "input": {"texts": batch},
                            "parameters": {"dimension": self._default_dim},
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    embeddings = data.get("output", {}).get("embeddings", [])
                    for emb in embeddings:
                        results.append(emb.get("embedding", []))
            span.set_attribute("result_count", len(results))
            return results
        except Exception as exc:
            span.record_exception(exc)
            raise
        finally:
            tracer.end_span(span)

    def embed_query(self, text: str, *, model: str | None = None) -> list[float]:
        return _embed_sync(self, text, model=model)


class OllamaEmbeddingsAdapter(EmbeddingsPort):
    def __init__(
        self,
        *,
        base_url: str = "http://localhost:11434",
        default_model: str = "nomic-embed-text",
    ) -> None:
        self._base_url = base_url
        self._default_model = default_model

    async def embed(
        self,
        texts: list[str],
        *,
        model: str = "nomic-embed-text",
    ) -> list[list[float]]:
        import httpx
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

        span = tracer.start_span(
            "embeddings.embed",
            attributes={"backend": "ollama", "model": model, "batch_size": len(texts)},
        )
        try:
            results: list[list[float]] = []
            async with httpx.AsyncClient(timeout=30.0) as client:
                for text in texts:
                    resp = await client.post(
                        f"{self._base_url}/api/embeddings",
                        json={"model": model, "prompt": text},
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    results.append(data.get("embedding", []))
            span.set_attribute("result_count", len(results))
            return results
        except Exception as exc:
            span.record_exception(exc)
            raise
        finally:
            tracer.end_span(span)

    def embed_query(self, text: str, *, model: str | None = None) -> list[float]:
        return _embed_sync(self, text, model=model)


_backend_factory: dict[str, EmbeddingsPort] = {}


def _create_backend(backend_name: str) -> EmbeddingsPort:
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()

    if backend_name == "ollama":
        return OllamaEmbeddingsAdapter(
            base_url=s.ollama_base_url if hasattr(s, "ollama_base_url") else "http://localhost:11434",
        )

    api_key = None
    base_url = None

    if backend_name in ("dashscope", "qwen"):
        if hasattr(s, "llm_providers"):
            provider_cfg = s.llm_providers.get("dashscope") or s.llm_providers.get("qwen")
            if provider_cfg is not None:
                api_key = provider_cfg.get("api_key") if hasattr(provider_cfg, "get") else None
        if not api_key:
            import os

            api_key = os.environ.get("DASHSCOPE_API_KEY")
        return DashScopeEmbeddingsAdapter(
            api_key=api_key,
            default_model=getattr(s, "knowledge_default_embedding_model", "text-embedding-v3"),
            default_dim=getattr(s, "knowledge_default_embedding_dim", 1024),
        )

    default_llm = s.default_llm_provider
    provider_cfg = s.llm_providers.get(default_llm) if hasattr(s, "llm_providers") else None

    if provider_cfg is not None:
        api_key = provider_cfg.get("api_key") if hasattr(provider_cfg, "get") else None
        base_url = provider_cfg.get("base_url") if hasattr(provider_cfg, "get") else None

    return OpenAIEmbeddingsAdapter(api_key=api_key, base_url=base_url)


def get_embeddings_backend(backend_name: str | None = None) -> EmbeddingsPort:
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    name = backend_name or getattr(s, "embeddings_backend", "openai") or "openai"

    if name not in _backend_factory:
        _backend_factory[name] = _create_backend(name)
    return _backend_factory[name]


def invalidate_embeddings_backends() -> None:
    global _backend_factory
    _backend_factory = {}


get_embeddings_adapter = get_embeddings_backend


EmbeddingsAdapter = OpenAIEmbeddingsAdapter
