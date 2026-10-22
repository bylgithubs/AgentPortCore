from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.contracts.engine import EnginePort
    from agentportcore.contracts.run import RunRequest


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

    def unregister(self, engine_slug: str) -> None:
        self._adapters.pop(engine_slug, None)

    def get(self, engine_slug: str) -> EnginePort | None:
        return self._adapters.get(engine_slug)

    def list_slugs(self) -> list[str]:
        return list(self._adapters.keys())

    async def create_run_via_engine(self, engine_slug: str, request: RunRequest):
        adapter = self.get(engine_slug)
        if adapter is None:
            raise ValueError(
                f"Unknown engine: {engine_slug}. Available: {self.list_slugs()}. "
                f"Register an EnginePort implementation or install the engine package."
            )
        return await adapter.create_run(request)


_registry = EngineRegistry()


def get_engine_registry() -> EngineRegistry:
    return _registry


def register_default_engines() -> None:
    """Auto-discover EnginePort implementations via Python entry_points.

    FastAPI lifespan.startup 时调用。任何包只要在其 pyproject.toml
    的 [project.entry-points."agentportcore.engines"] 下声明即可自动注册，
    无需硬编码 import。
    """
    try:
        from importlib.metadata import entry_points

        eps = entry_points(group="agentportcore.engines")
        for ep in eps:
            try:
                adapter_cls = ep.load()
                _registry.register(ep.name, adapter_cls())
            except Exception as e:
                logger.warning(f"Failed to register engine entry_point {ep.name}: {e}")
    except Exception as e:
        logger.debug(f"No entry_points available: {e}")
