from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.infrastructure.llm_gateway.model_factory import create_llm
from agentportcore.engine.infrastructure.observability.otel_tracer import tracer
from loguru import logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@dataclass
class ProviderHealth:
    name: str
    available: bool
    latency_ms: float = 0.0
    error_rate: float = 0.0
    last_check: float = 0.0
    rate_limited: bool = False


@dataclass
class FallbackChain:
    providers: list[str] = field(default_factory=list)
    current_index: int = 0

    def next(self) -> str | None:
        if not self.providers:
            return None
        self.current_index = (self.current_index + 1) % len(self.providers)
        return self.providers[self.current_index]


class LLMProviderGateway:
    """LLM Provider 统一网关（多 provider + 自动 fallback + 速率限制）

    底层复用 model_factory.create_llm() 创建 LangChain BaseChatModel。
    Fallback 链由 LangChain Runnable.with_fallbacks() 原生实现。

    额外能力：
    - 健康检查：每个 provider 独立跟踪可用状态
    - 速率限制标记：被限流时自动切换备用 provider
    """

    def __init__(self, providers: list[dict[str, Any]] | None = None) -> None:
        self._providers: dict[str, dict[str, Any]] = {}
        self._health: dict[str, ProviderHealth] = {}
        self._fallback: FallbackChain = FallbackChain()
        self._llm_cache: dict[tuple[str, float], Any] = {}
        if providers:
            for p in providers:
                self.register_provider(p)

    def register_provider(self, config: dict[str, Any]) -> None:
        name = config.get("name", "default")
        self._providers[name] = config
        self._health[name] = ProviderHealth(name=name, available=True)
        if name not in self._fallback.providers:
            self._fallback.providers.append(name)

    @property
    def provider_name(self) -> str:
        if not self._fallback.providers:
            return "unknown"
        current = self._fallback.providers[self._fallback.current_index]
        return current

    def _get_or_create_llm(self, *, model: str | None = None, temperature: float = 0.7) -> Any:
        cache_key = (model or "__default__", temperature)
        if cache_key in self._llm_cache:
            return self._llm_cache[cache_key]

        chain = self._fallback.providers if self._fallback.providers else None
        llm = create_llm(model=model, temperature=temperature, fallback_chain=chain)
        self._llm_cache[cache_key] = llm
        return llm

    @staticmethod
    def _messages_to_langchain(messages: list[dict]) -> list:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

        def _normalize_content(raw: Any) -> Any:
            if isinstance(raw, str):
                return raw
            if isinstance(raw, list):
                blocks: list[dict] = []
                for item in raw:
                    if isinstance(item, str):
                        blocks.append({"type": "text", "text": item})
                        continue
                    if not isinstance(item, dict):
                        continue
                    item_type = item.get("type", "text")
                    if item_type in ("text",):
                        text = item.get("text") or item.get("content") or ""
                        if text:
                            blocks.append({"type": "text", "text": text})
                    elif item_type in ("image", "image_url"):
                        url = item.get("url") or item.get("image_url") or item.get("data", "")
                        if isinstance(url, dict):
                            url = url.get("url", "")
                        if url:
                            blocks.append({"type": "image_url", "image_url": {"url": url}})
                    elif item_type in ("audio",):
                        audio_url = item.get("url") or item.get("data") or ""
                        if audio_url:
                            blocks.append({"type": "input_audio", "input_audio": {"data": audio_url}})
                    elif item_type in ("document", "pdf"):
                        doc_url = item.get("url") or item.get("data") or ""
                        if doc_url:
                            blocks.append({"type": "input_document", "input_document": {"url": doc_url}})
                if blocks:
                    return blocks
                return ""
            if raw is None:
                return ""
            return str(raw)

        lc_messages = []
        for msg in messages:
            role = msg.get("role", "user")
            normalized = _normalize_content(msg.get("content", ""))
            if role == "system":
                lc_messages.append(SystemMessage(content=normalized if isinstance(normalized, str) else str(normalized)))
            elif role == "assistant":
                lc_messages.append(AIMessage(content=normalized))
            else:
                lc_messages.append(HumanMessage(content=normalized))
        return lc_messages

    async def chat(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        stream: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> Any:
        llm = self._get_or_create_llm(model=model, temperature=temperature)
        lc_msgs = self._messages_to_langchain(messages)

        span = tracer.start_span(
            f"llm_call.{self.provider_name}",
            attributes={
                "llm.provider": self.provider_name,
                "llm.model": model or "default",
                "llm.temperature": temperature,
                "llm.max_tokens": max_tokens or 0,
                "llm.message_count": len(messages),
                "llm.stream": stream,
            },
        )
        start = time.time()
        try:
            if stream:
                chunks: list[Any] = []
                async for chunk in llm.astream(lc_msgs):
                    chunks.append(chunk)
                elapsed_ms = (time.time() - start) * 1000
                self._record_success(elapsed_ms)
                span.add_event("llm_call.success", {"llm.elapsed_ms": round(elapsed_ms, 1)})
                return chunks[-1] if chunks else None
            else:
                result = await llm.ainvoke(lc_msgs)
                elapsed_ms = (time.time() - start) * 1000
                self._record_success(elapsed_ms)
                span.add_event("llm_call.success", {"llm.elapsed_ms": round(elapsed_ms, 1)})
                return result
        except Exception as exc:
            elapsed_ms = (time.time() - start) * 1000
            self._record_failure(elapsed_ms, exc)
            span.record_exception(exc)
            raise
        finally:
            tracer.end_span(span)

    async def stream(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AsyncIterator[Any]:
        llm = self._get_or_create_llm(model=model, temperature=temperature)
        lc_msgs = self._messages_to_langchain(messages)

        span = tracer.start_span(
            f"llm_stream.{self.provider_name}",
            attributes={
                "llm.provider": self.provider_name,
                "llm.model": model or "default",
                "llm.temperature": temperature,
                "llm.max_tokens": max_tokens or 0,
                "llm.message_count": len(messages),
                "llm.stream": True,
            },
        )
        start = time.time()
        chunk_count = 0
        try:
            async for chunk in llm.astream(lc_msgs):
                chunk_count += 1
                yield chunk
            elapsed_ms = (time.time() - start) * 1000
            self._record_success(elapsed_ms)
            span.add_event(
                "llm_stream.success",
                {"llm.elapsed_ms": round(elapsed_ms, 1), "llm.chunk_count": chunk_count},
            )
        except Exception as exc:
            elapsed_ms = (time.time() - start) * 1000
            self._record_failure(elapsed_ms, exc)
            span.record_exception(exc)
            raise
        finally:
            tracer.end_span(span)

    async def health_check(self) -> dict[str, Any]:
        return {
            name: {
                "available": h.available,
                "latency_ms": round(h.latency_ms, 1),
                "error_rate": round(h.error_rate, 3),
                "rate_limited": h.rate_limited,
                "last_check": h.last_check,
            }
            for name, h in self._health.items()
        }

    async def invoke_text(
        self,
        prompt: str,
        *,
        model: str | None = None,
        temperature: float = 0.7,
    ) -> str:
        result = await self.chat(
            [{"role": "user", "content": prompt}],
            model=model,
            temperature=temperature,
        )
        if isinstance(result, str):
            return result
        if hasattr(result, "content"):
            return str(result.content)
        return str(result)

    def mark_provider_healthy(self, name: str) -> None:
        if name in self._health:
            self._health[name].available = True
            self._health[name].rate_limited = False
            self._health[name].last_check = time.time()

    def mark_provider_unhealthy(self, name: str, *, rate_limited: bool = False) -> None:
        if name in self._health:
            self._health[name].available = False
            self._health[name].rate_limited = rate_limited
            self._health[name].last_check = time.time()
            next_provider = self._fallback.next()
            if next_provider:
                self.mark_provider_healthy(next_provider)

    def _record_success(self, elapsed_ms: float) -> None:
        current = self.provider_name
        if current in self._health:
            h = self._health[current]
            h.latency_ms = elapsed_ms
            h.error_rate = 0.0
            h.available = True
            h.rate_limited = False
            h.last_check = time.time()

    def _record_failure(self, elapsed_ms: float, exc: Exception) -> None:
        current = self.provider_name
        if current in self._health:
            h = self._health[current]
            h.latency_ms = elapsed_ms
            h.error_rate = min(h.error_rate + 0.2, 1.0)
            h.last_check = time.time()
            if h.error_rate >= 0.6 or "rate" in str(exc).lower() or "429" in str(exc):
                logger.warning(f"provider {current} unhealthy (error_rate={h.error_rate:.1%}), switching fallback")
                self.mark_provider_unhealthy(current, rate_limited="429" in str(exc))


_gateway: LLMProviderGateway | None = None


def get_llm_gateway() -> LLMProviderGateway:
    global _gateway
    if _gateway is None:
        _gateway = LLMProviderGateway()
    return _gateway
