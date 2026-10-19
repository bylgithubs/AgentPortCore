from __future__ import annotations

from typing import Any

from loguru import logger


class AsyncPostgresCheckpointStore:
    """CheckpointStorePort 实现。基于 langgraph-checkpoint-postgres 的 AsyncPostgresSaver。

    LangGraph 原生 checkpoint 机制：保存 / 加载 graph state snapshot，
    支持会话恢复、多轮连续对话、replay 调试。
    """

    def __init__(self):
        self._saver: Any = None
        self._conn: Any = None

    async def setup(self) -> None:
        """Initialize checkpoint tables in PG if not exist."""
        await self._ensure_saver()

    async def _ensure_saver(self) -> Any:
        if self._saver is not None and self._conn is not None:
            try:
                if not self._conn.is_closed():
                    return self._saver
            except Exception:
                self._saver = None
                self._conn = None
        try:
            from agentmesh.shared.config.settings import get_settings
            from langgraph.checkpoint.postgres._ainternal import AsyncConnection
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            s = get_settings()
            conn_string = s.DB_URL.replace("+asyncpg", "")
            self._conn = await AsyncConnection.connect(
                conn_string, autocommit=True, prepare_threshold=0
            )
            self._saver = AsyncPostgresSaver(conn=self._conn)
            await self._saver.setup()
            logger.info("AsyncPostgresCheckpointStore initialized (persistent psycopg)")
        except ImportError:
            logger.warning("langgraph-checkpoint-postgres not available, checkpoint store disabled")
            self._saver = None
            self._conn = None
        except Exception as e:
            logger.warning(f"AsyncPostgresCheckpointStore init failed: {e}")
            self._saver = None
            self._conn = None
        return self._saver

    async def save(self, thread_id: str, checkpoint: Any, metadata: dict[str, Any] | None = None) -> str:
        saver = await self._ensure_saver()
        if saver is None:
            return ""
        try:
            from langchain_core.runnables import RunnableConfig

            config = RunnableConfig(configurable={"thread_id": thread_id})
            saved = await saver.aput(config, checkpoint, metadata or {})
            return str(saved.get("id", ""))
        except Exception as e:
            logger.warning(f"Checkpoint save failed: {e}")
            return ""

    async def load(self, thread_id: str) -> Any | None:
        saver = await self._ensure_saver()
        if saver is None:
            return None
        try:
            from langchain_core.runnables import RunnableConfig

            config = RunnableConfig(configurable={"thread_id": thread_id})
            return await saver.aget_tuple(config)
        except Exception as e:
            logger.warning(f"Checkpoint load failed: {e}")
            return None

    async def replay(self, thread_id: str, checkpoint_id: str | None = None) -> Any:
        return await self.load(thread_id)

    async def list_checkpoints(self, thread_id: str, limit: int = 50) -> list[dict[str, Any]]:
        saver = await self._ensure_saver()
        if saver is None:
            return []
        try:
            from langchain_core.runnables import RunnableConfig

            config = RunnableConfig(configurable={"thread_id": thread_id})
            history = saver.alist(config)
            result = []
            async for item in history:
                result.append({"id": str(item.config.get("configurable", {}).get("checkpoint_id", ""))})
                if len(result) >= limit:
                    break
            return result
        except Exception as e:
            logger.warning(f"List checkpoints failed: {e}")
            return []
