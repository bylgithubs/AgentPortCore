from __future__ import annotations

from typing import Any

from loguru import logger


def _instantiate_provider(provider_type: str, model: str, temperature: float, config: dict[str, Any]) -> Any:
    if provider_type == "openai":
        from langchain_openai import ChatOpenAI

        kwargs = {"model": model, "temperature": temperature, "streaming": True}
        if config.get("base_url"):
            kwargs["base_url"] = config["base_url"]
        if config.get("api_key"):
            kwargs["api_key"] = config["api_key"]
        return ChatOpenAI(**kwargs)

    if provider_type == "anthropic":
        from langchain_anthropic import ChatAnthropic

        kwargs = {"model": model, "temperature": temperature, "streaming": True}
        if config.get("api_key"):
            kwargs["api_key"] = config["api_key"]
        return ChatAnthropic(**kwargs)

    if provider_type == "deepseek":
        from langchain_openai import ChatOpenAI

        kwargs = {
            "model": model,
            "temperature": temperature,
            "streaming": True,
            "base_url": config.get("base_url", "https://api.deepseek.com"),
        }
        if config.get("api_key"):
            kwargs["api_key"] = config["api_key"]
        return ChatOpenAI(**kwargs)

    if provider_type == "ollama":
        try:
            from langchain_ollama import ChatOllama
        except ImportError:
            from langchain_community.chat_models import ChatOllama  # type: ignore[no-redef]

        kwargs = {"model": model, "temperature": temperature, "streaming": True}
        if config.get("base_url"):
            kwargs["base_url"] = config["base_url"]
        return ChatOllama(**kwargs)

    if provider_type in ("qwen", "dashscope"):
        from langchain_community.chat_models.tongyi import ChatTongyi

        kwargs = {"model": model, "temperature": temperature, "streaming": True}
        if config.get("api_key"):
            kwargs["dashscope_api_key"] = config["api_key"]
        return ChatTongyi(**kwargs)

    raise ValueError(f"Unsupported LLM provider type: {provider_type}")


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
