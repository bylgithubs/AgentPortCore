"""LangGraph 持久化存储工厂 — PostgresStore / PostgresSaver.

为 TaskProgressStore 和主图 checkpoint 提供 PG 持久化能力,
实现跨进程断点续跑和任务进度共享.

降级策略:
  - PG 不可用时回退 InMemoryStore / MemorySaver, 不阻断主流程
  - 通过环境变量 LANGGRAPH_POSTGRES_DSN 或 settings.database_url 提供 DSN
"""
from __future__ import annotations

import os
from typing import Any

from loguru import logger

_active_connections: list[Any] = []


def _get_dsn() -> str | None:
    """获取 PG DSN — 优先环境变量, 其次 settings.database_url."""
    dsn = os.getenv("LANGGRAPH_POSTGRES_DSN")
    if dsn:
        return dsn
    try:
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        dsn = settings.database_url
        if not dsn:
            return None
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        return dsn
    except Exception:
        return None


def create_store() -> Any:
    """创建 LangGraph Store — 优先 PostgresStore, 回退 InMemoryStore.

    PostgresStore 支持跨进程任务进度共享 (断点续跑核心依赖).
    使用持久化 psycopg 连接 (autocommit=True) 保证 Store 操作可用.
    通过 psycopg_connect 自动注入慢查询标记 cursor_factory.
    """
    dsn = _get_dsn()
    if dsn:
        try:
            from langgraph.store.postgres import PostgresStore

            from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

            conn = psycopg_connect(dsn, autocommit=True)
            _active_connections.append(conn)
            store = PostgresStore(conn)
            try:
                store.setup()
            except Exception as setup_exc:
                logger.debug(f"[store_factory] PostgresStore setup skipped (tables may exist): {setup_exc}")
            logger.info("[store_factory] PostgresStore created with persistent conn")
            return store
        except Exception as exc:
            logger.warning(f"[store_factory] PostgresStore init failed, fallback to InMemoryStore: {exc}")
    try:
        from langgraph.store.memory import InMemoryStore

        logger.info("[store_factory] InMemoryStore created (fallback)")
        return InMemoryStore()
    except Exception as exc:
        logger.warning(f"[store_factory] InMemoryStore init failed: {exc}")
        return None


def create_checkpointer() -> Any:
    """创建 LangGraph Checkpointer — 优先 PostgresSaver, 回退 MemorySaver.

    PostgresSaver 支持跨进程断点续跑 (主图 checkpoint 持久化).
    """
    dsn = _get_dsn()
    if dsn:
        try:
            from langgraph.checkpoint.postgres import PostgresSaver

            checkpointer = PostgresSaver.from_conn_string(dsn)
            logger.info("[store_factory] PostgresSaver created")
            return checkpointer
        except Exception as exc:
            logger.warning(f"[store_factory] PostgresSaver init failed, fallback to MemorySaver: {exc}")
    try:
        from langgraph.checkpoint.memory import MemorySaver

        logger.info("[store_factory] MemorySaver created (fallback)")
        return MemorySaver()
    except Exception as exc:
        logger.warning(f"[store_factory] MemorySaver init failed: {exc}")
        return None


async def shutdown_store() -> None:
    """优雅关闭所有持久化连接."""
    while _active_connections:
        conn = _active_connections.pop()
        try:
            conn.close()
        except Exception as exc:
            logger.debug(f"[store_factory] close connection failed: {exc}")
    logger.info("[store_factory] all connections closed")


__all__ = ["create_checkpointer", "create_store", "shutdown_store"]