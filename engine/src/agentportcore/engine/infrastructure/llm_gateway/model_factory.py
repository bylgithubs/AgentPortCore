from __future__ import annotations

from typing import Any

from loguru import logger


_PROVIDER_ALIAS: dict[str, str] = {
    "openai": "openai",
    "anthropic": "anthropic",
    "deepseek": "openai",
    "ollama": "ollama",
    "qwen": "openai",
    "dashscope": "openai",
}

_PROVIDER_DEFAULT_BASE_URL: dict[str, str] = {
    "deepseek": "https://api.deepseek.com",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
}


def _instantiate_provider(provider_type: str, model: str, temperature: float, config: Any) -> Any:
    """使用官方 init_chat_model 工厂零硬编码创建 LLM 实例."""
    from langchain.chat_models import init_chat_model

    model_provider = _PROVIDER_ALIAS.get(provider_type, "openai")

    kwargs: dict[str, Any] = {
        "model": model,
        "temperature": temperature,
    }
    if model_provider == "openai":
        kwargs["stream_usage"] = True

    base_url = config.get("base_url") if hasattr(config, "get") else None
    if not base_url and provider_type in _PROVIDER_DEFAULT_BASE_URL:
        base_url = _PROVIDER_DEFAULT_BASE_URL[provider_type]
    if base_url:
        kwargs["base_url"] = base_url

    api_key = config.get("api_key") if hasattr(config, "get") else None
    if api_key:
        kwargs["api_key"] = api_key.get_secret_value() if hasattr(api_key, "get_secret_value") else api_key

    return init_chat_model(model_provider=model_provider, **kwargs)


def create_llm(
    model: str | None = None,
    *,
    temperature: float = 0.7,
    fallback_chain: list[str] | None = None,
) -> Any:
    """创建带自动 fallback 链的 LangChain LLM 实例。

    Fallback 链顺序：主 provider → 备用 provider1 → 备用 provider2 ...
    使用 LangChain Runnable.with_fallbacks() 原生机制。
    """
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()

    providers_cfg = settings.llm_providers or {}

    primary_provider = settings.default_llm_provider
    primary_config = providers_cfg.get(primary_provider, {})
    primary_model = model or primary_config.get("model", "gpt-4o-mini")

    llms = [_instantiate_provider(primary_provider, primary_model, temperature, primary_config)]

    chain = fallback_chain if fallback_chain is not None else settings.default_llm_fallback_chain
    for fallback_provider in chain:
        if fallback_provider == primary_provider:
            continue
        fallback_config = providers_cfg.get(fallback_provider, {})
        fallback_model = fallback_config.get("model", primary_model)
        try:
            fb_llm = _instantiate_provider(fallback_provider, fallback_model, temperature, fallback_config)
            llms.append(fb_llm)
        except Exception as exc:
            logger.warning(f"failed to instantiate fallback provider {fallback_provider}: {exc}")

    if len(llms) == 1:
        return llms[0]

    primary = llms[0]
    fallbacks = llms[1:]
    logger.info(
        f"LLM fallback chain configured: {primary_provider} -> {[settings.llm_providers.get(p, {}).get('model', p) for p in chain if p != primary_provider]}"
    )
    return primary.with_fallbacks(fallbacks)