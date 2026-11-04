from __future__ import annotations

from typing import Any

from loguru import logger


class LLMGateway:
    """统一 LLM 网关 — 多 Provider 路由, 复用现有 dashscope/deepseek/openai 配置."""

    _instance: LLMGateway | None = None
    _lock = __import__("asyncio").Lock()

    def __new__(cls) -> LLMGateway:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._cache: dict[str, Any] = {}

    def get_chat_model(
        self,
        *,
        provider: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> Any:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        provider = provider or s.default_llm_provider
        cache_key = f"{provider}:{temperature}:{max_tokens}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        provider_cfg = s.llm_providers.get(provider)
        if provider_cfg is None:
            raise ValueError(f"LLM provider '{provider}' not configured. Available: {list(s.llm_providers.keys())}")

        model_name = provider_cfg.model or s.default_llm_model
        api_key = provider_cfg.get_plain_api_key()
        base_url = provider_cfg.base_url

        if temperature is None:
            temperature = s.default_llm_temperature
        if max_tokens is None:
            max_tokens = s.default_llm_max_tokens

        kwargs: dict[str, Any] = {
            "model": model_name,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if api_key:
            kwargs["api_key"] = api_key
        if base_url:
            kwargs["base_url"] = base_url

        model = self._create_model(provider, kwargs)
        self._cache[cache_key] = model
        logger.info(f"[LLMGateway] created model provider={provider} model={model_name}")
        return model

    def _create_model(self, provider: str, kwargs: dict[str, Any]) -> Any:
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(**kwargs)


llm_gateway = LLMGateway()