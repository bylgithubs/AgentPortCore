from __future__ import annotations

from typing import TYPE_CHECKING

from agentmesh.contracts.engine import EnginePort
from loguru import logger

if TYPE_CHECKING:
    from agentmesh.contracts.run import RunRequest


class EngineRegistry:
    """EnginePort 注册表 + 选择器。

    Layer4 产品域或 API Gateway 通过 engine_slug 选择引擎。
    每个引擎独立实现 EnginePort，这里统一管理。
    """

    def __init__(self):
        self._adapters: dict[str, EnginePort] = {}

    def register(self, engine_slug: str, adapter: EnginePort) -> None:
        self._adapters[engine_slug] = adapter
        logger.info(f"Engine registered: {engine_slug}")

    def get(self, engine_slug: str) -> EnginePort | None:
        return self._adapters.get(engine_slug)

    def list_slugs(self) -> list[str]:
        return list(self._adapters.keys())

    async def create_run_via_engine(
        self, engine_slug: str, request: "RunRequest"
    ):
        adapter = self.get(engine_slug)
        if adapter is None:
            raise ValueError(f"Unknown engine: {engine_slug}. Available: {self.list_slugs()}")
        return await adapter.create_run(request)


_registry = EngineRegistry()


def get_engine_registry() -> EngineRegistry:
    return _registry


def register_default_engines() -> None:
    """注册所有已配置的引擎适配器。

    在 FastAPI lifespan.startup 时调用，
    将 EnginePort 实现注入全局 Registry。
    """
    from agentmesh.engines.langgraph_pg.infrastructure.engine_adapter import LangGraphPgEngineAdapter
    from agentmesh.engines.deepagents.infrastructure.engine_adapter import DeepAgentsAdapter

    _registry.register("langgraph_pg", LangGraphPgEngineAdapter())
    _registry.register("deepagents", DeepAgentsAdapter())