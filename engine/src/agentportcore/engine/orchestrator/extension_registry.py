from __future__ import annotations

import importlib
from typing import Any

from loguru import logger

from agentportcore.engine.orchestrator.extension_point import ExtensionPoint


_EXTENSION_REGISTRY: dict[str, ExtensionPoint] = {}
_LOADED_FROM_CONFIG: set[str] = set()


def register_extension(ext: ExtensionPoint) -> None:
    """注册一个扩展点实例（供代码显式注册或配置驱动加载使用）。"""
    _EXTENSION_REGISTRY[ext.name] = ext
    logger.info(f"[extension] registered: {ext.name}")


def get_extensions() -> list[ExtensionPoint]:
    """返回当前已注册的所有扩展点（按配置顺序）。"""
    return list(_EXTENSION_REGISTRY.values())


async def load_extensions_from_config() -> list[ExtensionPoint]:
    """从 unified_runtime_config.extensions 加载启用的扩展点。

    配置格式：
      config_group='extensions', config_key='enabled',
      config_value='["rag", "file_pipeline"]'
    或：
      config_value='[{"name": "rag", "module": "agentportcore...RAGExtension"}]'
    """
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from sqlalchemy import text

        async with db_manager.session() as db:
            result = await db.execute(text(
                "SELECT config_value FROM agentportcore.unified_runtime_config "
                "WHERE config_group = 'extensions' AND config_key = 'enabled'"
            ))
            row = result.fetchone()
    except Exception as exc:
        logger.debug(f"[extension] config load skipped: {exc}")
        return []

    if not row or not row[0]:
        return []

    import json
    try:
        config_value = row[0]
        if isinstance(config_value, str):
            config_value = json.loads(config_value)
    except Exception as exc:
        logger.warning(f"[extension] invalid config json: {exc}")
        return []

    loaded: list[ExtensionPoint] = []
    for entry in config_value:
        if isinstance(entry, str):
            name = entry
            module_path = None
        elif isinstance(entry, dict):
            name = entry.get("name")
            module_path = entry.get("module")
        else:
            continue

        if not name or name in _LOADED_FROM_CONFIG:
            continue

        if module_path:
            try:
                mod_name, cls_name = module_path.rsplit(".", 1)
                mod = importlib.import_module(mod_name)
                cls = getattr(mod, cls_name)
                ext = cls()
                register_extension(ext)
                _LOADED_FROM_CONFIG.add(name)
                loaded.append(ext)
            except Exception as exc:
                logger.warning(f"[extension] failed to load {name} from {module_path}: {exc}")

    return loaded


async def invoke_on_analyze(state: dict[str, Any]) -> dict[str, Any]:
    """依次调用所有已注册扩展的 on_analyze, 返回合并的 state 更新。"""
    merged: dict[str, Any] = {}
    for ext in get_extensions():
        try:
            result = await ext.on_analyze(state)
            if isinstance(result, dict):
                merged.update(result)
        except Exception as exc:
            logger.debug(f"[extension] {ext.name}.on_analyze error: {exc}")
    return merged


async def invoke_on_plan(plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for ext in get_extensions():
        try:
            result = await ext.on_plan(plan, state)
            if isinstance(result, dict):
                merged.update(result)
        except Exception as exc:
            logger.debug(f"[extension] {ext.name}.on_plan error: {exc}")
    return merged


async def invoke_on_security(plan: dict[str, Any], security_result: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for ext in get_extensions():
        try:
            result = await ext.on_security(plan, security_result)
            if isinstance(result, dict):
                merged.update(result)
        except Exception as exc:
            logger.debug(f"[extension] {ext.name}.on_security error: {exc}")
    return merged


async def invoke_on_execute(task: dict[str, Any], result: Any) -> Any:
    """依次调用所有已注册扩展的 on_execute, 返回最终处理后的 result。

    扩展可在任务执行后对结果做后处理（文件管道、MCP 结果转换等）。
    任一扩展抛出异常时跳过该扩展, 不影响主流程。
    """
    current = result
    for ext in get_extensions():
        try:
            processed = await ext.on_execute(task, current)
            if processed is not None:
                current = processed
        except Exception as exc:
            logger.debug(f"[extension] {ext.name}.on_execute error: {exc}")
    return current