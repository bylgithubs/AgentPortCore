from __future__ import annotations

import logging
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


_DEFAULT_ROUTING: dict[str, dict[str, Any]] = {
    "L1": {"model": None, "temperature": 0.1, "fallbacks": []},
    "L2": {"model": None, "temperature": 0.1, "fallbacks": []},
    "L3": {"model": None, "temperature": 0.1, "fallbacks": []},
    "L4": {"model": None, "temperature": 0.1, "fallbacks": []},
}


class ModelRouter:
    """多模型路由器 — 按复杂度 L1-L4 选择模型 (实施方案 阶段2).

    读取 PG unified_runtime_config.model_routing 配置:
      {
        "L1": {"model": "gpt-4o-mini", "temperature": 0.1, "fallbacks": [...]},
        "L2": {...},
        "L3": {...},
        "L4": {...},
      }

    用法:
      router = ModelRouter()
      cfg = router.route("L2")  # {"model": "gpt-4o-mini", "temperature": 0.1, "fallbacks": [...]}
    """

    def __init__(self, config_loader: Any | None = None) -> None:
        self._config_loader = config_loader
        self._routing: dict[str, dict[str, Any]] | None = None

    async def _get_config_loader(self) -> Any:
        if self._config_loader is not None:
            return self._config_loader
        from agentportcore.engine.config_loader import ConfigDomainLoaderV5
        return ConfigDomainLoaderV5()

    async def _load_routing(self) -> dict[str, dict[str, Any]]:
        if self._routing is not None:
            return self._routing

        try:
            cl = await self._get_config_loader()
            all_cfg = await cl.load_all()
            routing = all_cfg.get("model_routing", {})
            if isinstance(routing, dict) and routing:
                self._routing = routing
                return routing
        except Exception as exc:
            logger.warning(f"[ModelRouter] load routing failed: {exc}, using defaults")

        self._routing = _DEFAULT_ROUTING
        return _DEFAULT_ROUTING

    async def route(self, complexity: str) -> dict[str, Any]:
        """按复杂度返回模型配置.

        Returns:
            {"model": str|None, "temperature": float, "fallbacks": list[str]}
        """
        routing = await self._load_routing()
        cfg = routing.get(complexity) or routing.get("L2") or _DEFAULT_ROUTING["L2"]
        return {
            "model": cfg.get("model"),
            "temperature": cfg.get("temperature", 0.1),
            "fallbacks": cfg.get("fallbacks", []),
        }

    def invalidate(self) -> None:
        self._routing = None


__all__ = ["ModelRouter"]
