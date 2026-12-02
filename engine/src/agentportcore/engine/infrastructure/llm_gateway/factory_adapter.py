from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.ports.llm_factory import LLMFactoryPort


class LangChainLLMFactory(LLMFactoryPort):
    def create_llm(
        self,
        model: str | None = None,
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
    ) -> Any:
        from agentportcore.engine.infrastructure.llm_gateway.model_factory import create_llm

        return create_llm(model=model, temperature=temperature, max_tokens=max_tokens)


_factory: LLMFactoryPort | None = None


def get_llm_factory() -> LLMFactoryPort:
    global _factory
    if _factory is None:
        _factory = LangChainLLMFactory()
    return _factory
