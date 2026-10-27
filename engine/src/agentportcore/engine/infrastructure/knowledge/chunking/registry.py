from __future__ import annotations

from typing import TYPE_CHECKING

from agentportcore.engine.infrastructure.observability.otel_tracer import traced
from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.chunker import ChunkerPort

_STRATEGY_MAP: dict[str, ChunkerPort] | None = None


def _load_settings_extensions() -> dict[str, ChunkerPort]:
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        ext_paths = s.knowledge_chunker_extensions or []
    except Exception:
        return {}

    ext: dict[str, ChunkerPort] = {}
    for entry in ext_paths:
        try:
            if isinstance(entry, str):
                import importlib

                mod_path, cls_name = entry.rsplit(":", 1)
                mod = importlib.import_module(mod_path)
                cls = getattr(mod, cls_name)
                instance = cls()
                name = getattr(instance, "strategy_name", None) or cls_name.lower().replace("chunker", "")
                ext[name] = instance
                logger.info(f"Chunker registry: loaded extension '{name}' from {entry}")
            elif isinstance(entry, dict):
                mod_path = entry["module"]
                cls_name = (
                    entry.get("class") or mod_path.rsplit(".", 1)[-1].replace("chunker", "").capitalize() + "Chunker"
                )
                name = entry.get("name") or cls_name.lower().replace("chunker", "")
                import importlib

                mod = importlib.import_module(mod_path)
                cls = getattr(mod, cls_name)
                ext[name] = cls()
                logger.info(f"Chunker registry: loaded extension '{name}' from {mod_path}")
        except Exception as exc:
            logger.warning(f"Chunker registry: failed to load extension {entry}: {exc}")

    return ext


def _build_map() -> dict[str, ChunkerPort]:
    global _STRATEGY_MAP
    if _STRATEGY_MAP is not None:
        return _STRATEGY_MAP

    from agentportcore.engine.infrastructure.knowledge.chunking.parent_child import ParentChildChunker
    from agentportcore.engine.infrastructure.knowledge.chunking.ragflow_semantic import RagflowSemanticChunker
    from agentportcore.engine.infrastructure.knowledge.chunking.recursive import RecursiveChunker
    from agentportcore.engine.infrastructure.knowledge.chunking.semantic import SemanticChunker
    from agentportcore.engine.infrastructure.knowledge.chunking.separator import SeparatorChunker

    _STRATEGY_MAP = {
        "recursive": RecursiveChunker(),
        "semantic": SemanticChunker(),
        "separator": SeparatorChunker(),
        "parent_child": ParentChildChunker(),
        "ragflow_semantic": RagflowSemanticChunker(),
        "default": RecursiveChunker(),
    }

    extensions = _load_settings_extensions()
    _STRATEGY_MAP.update(extensions)

    return _STRATEGY_MAP


@traced("chunking.get_chunker", attr_keys=("strategy",))
def get_chunker(strategy: str | None = None) -> ChunkerPort:
    m = _build_map()
    key = (strategy or "default").lower()
    if key not in m:
        logger.warning(f"Unknown chunking strategy '{strategy}'; falling back to recursive")
        return m["default"]
    return m[key]


def list_strategies() -> list[str]:
    m = _build_map()
    return sorted(k for k in m if k != "default")


@traced("chunking.reload_extensions")
def reload_extensions() -> dict[str, ChunkerPort]:
    global _STRATEGY_MAP
    _STRATEGY_MAP = None
    return _build_map()
