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
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> Any:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        provider = provider or s.default_llm_provider
        cache_key = f"{provider}:{model}:{temperature}:{max_tokens}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        provider_cfg = s.llm_providers.get(provider)
        if provider_cfg is None:
            raise ValueError(f"LLM provider '{provider}' not configured. Available: {list(s.llm_providers.keys())}")

        model_name = model or provider_cfg.model or s.default_llm_model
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

    def structured(self, llm: Any, schema: type, *, force_json_object: bool = True) -> Any:
        if force_json_object:
            llm_with_json = llm.bind(response_format={"type": "json_object"})
            return _StructuredFallback(llm_with_json, schema)
        try:
            return llm.with_structured_output(schema)
        except Exception as exc:
            logger.warning(f"[LLMGateway] with_structured_output failed, fallback JSON+parse: {exc}")
            llm_with_json = llm.bind(response_format={"type": "json_object"})
            return _StructuredFallback(llm_with_json, schema)


class _StructuredFallback:
    def __init__(self, llm: Any, schema: type) -> None:
        self._llm = llm
        self._schema = schema

    def _as_runnable(self) -> Any:
        from langchain_core.runnables import RunnableLambda
        return RunnableLambda(self._ainvoke_wrapper)

    def __or__(self, other: Any) -> Any:
        return self._as_runnable() | other

    def __ror__(self, other: Any) -> Any:
        return other | self._as_runnable()

    async def _ainvoke_wrapper(self, *args: Any, **kwargs: Any) -> Any:
        return await self.ainvoke(*args, **kwargs)

    def _parse(self, text: str) -> Any:
        import json
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = lines[1:] if lines[0].startswith("```") else lines
            lines = lines[:-1] if lines[-1].strip() == "```" else lines
            text = "\n".join(lines).strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
        try:
            obj = json.loads(text)
        except Exception:
            import re
            m = re.search(r"\{[\s\S]*\}", text)
            if m:
                try:
                    obj = json.loads(m.group(0))
                except Exception:
                    obj = {}
            else:
                obj = {}
        return self._schema.model_validate(obj)

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        result = await self._llm.ainvoke(*args, **kwargs)
        text = result.content if hasattr(result, "content") else str(result)
        return self._parse(text)

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        result = self._llm.invoke(*args, **kwargs)
        text = result.content if hasattr(result, "content") else str(result)
        return self._parse(text)


llm_gateway = LLMGateway()