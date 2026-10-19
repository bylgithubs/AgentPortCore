from __future__ import annotations

from typing import Any

from loguru import logger


class AsyncPostgresCheckpointStore:
    """CheckpointStorePort 实现。

    优先级：langgraph-checkpoint-postgres AsyncPostgresSaver → langgraph InMemorySaver fallback。
    本地开发无 Postgres 时自动用内存存储，保证 checkpoint 机制始终可用。
    """

    def __init__(self):
        self._saver: Any = None
        self._conn: Any = None
        self._backend: str = "none"

    async def setup(self) -> None:
        await self._ensure_saver()

    def get_langgraph_saver(self) -> Any | None:
        return self._saver

    @property
    def backend(self) -> str:
        return self._backend

    async def _ensure_saver(self) -> Any:
        if self._saver is not None:
            return self._saver
        if self._backend == "disabled":
            return None

        saver = await self._try_postgres_saver()
        if saver is not None:
            self._saver = saver
            self._backend = "postgres"
            return saver

        saver = self._try_memory_saver()
        if saver is not None:
            self._saver = saver
            self._backend = "memory"
            logger.info("Checkpoint store falling back to InMemorySaver (no Postgres)")
            return saver

        logger.warning("No checkpoint backend available — checkpoint disabled")
        return None

    async def _try_postgres_saver(self) -> Any | None:
        try:
            from agentmesh.shared.config.settings import get_settings
            from langgraph.checkpoint.postgres._ainternal import AsyncConnection
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            s = get_settings()
            conn_string = s.DB_URL.replace("+asyncpg", "")
            self._conn = await AsyncConnection.connect(
                conn_string, autocommit=True, prepare_threshold=0
            )
            saver = AsyncPostgresSaver(conn=self._conn)
            await saver.setup()
            logger.info("AsyncPostgresCheckpointStore initialized (persistent)")
            return saver
        except ImportError:
            logger.info("langgraph-checkpoint-postgres not installed")
        except Exception as e:
            logger.info(f"Postgres checkpoint unavailable ({e}), will try memory fallback")
            self._conn = None
        return None

    def _try_memory_saver(self) -> Any | None:
        try:
            from langgraph.checkpoint.memory import InMemorySaver

            return InMemorySaver()
        except ImportError:
            logger.warning("langgraph checkpoint modules not available")
            return None

    async def save(
        self,
        thread_id: str,
        checkpoint: Any,
        metadata: dict[str, Any] | None = None,
        new_versions: Any | None = None,
    ) -> str:
        """手动保存 checkpoint。

        注意：LangGraph compile(checkpointer=saver) 会自动调用此方法（通过 saver.aput）。
        手动调用时 checkpoint 需是完整的 LangGraph checkpoint 对象（含 channel_values），
        外部通常只需 compile(checkpointer=...) + ainvoke 让 LangGraph 自动处理。
        """
        saver = await self._ensure_saver()
        if saver is None:
            return ""
        try:
            from langchain_core.runnables import RunnableConfig

            config = RunnableConfig(configurable={"thread_id": thread_id, "checkpoint_ns": ""})
            if new_versions is None or isinstance(new_versions, tuple):
                new_versions = {}

            import uuid as _uuid
            from datetime import datetime, timezone

            if isinstance(checkpoint, dict) and "channel_values" not in checkpoint:
                checkpoint = {
                    "v": 4,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "id": str(_uuid.uuid4()),
                    "channel_values": checkpoint,
                    "channel_versions": {},
                    "versions_seen": {},
                    "updated_channels": [],
                }

            saved = await saver.aput(config, checkpoint, metadata or {}, new_versions)
            cid = saved.get("configurable", {}).get("checkpoint_id", "") if isinstance(saved, dict) else ""
            return str(cid)
        except Exception as e:
            logger.warning(f"Checkpoint save failed: {e}")
            return ""

    async def load(self, thread_id: str) -> Any | None:
        saver = await self._ensure_saver()
        if saver is None:
            return None
        try:
            from langchain_core.runnables import RunnableConfig

            config = RunnableConfig(configurable={"thread_id": thread_id, "checkpoint_ns": ""})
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

            config = RunnableConfig(configurable={"thread_id": thread_id, "checkpoint_ns": ""})
            history = saver.alist(config)
            result = []
            async for item in history:
                cid = (
                    item.config.get("configurable", {}).get("checkpoint_id", "")
                    if hasattr(item, "config")
                    else ""
                )
                result.append({"id": str(cid)})
                if len(result) >= limit:
                    break
            return result
        except Exception as e:
            logger.warning(f"List checkpoints failed: {e}")
            return []