from __future__ import annotations

import uuid
from typing import Any

from loguru import logger


class SessionMemoryService:
    """会话记忆服务：增量摘要树 + 会话级记忆存取。

    - 维护 conversations.summary（根摘要）
    - 维护 conversation_summary_nodes（摘要树节点）
    - 支持窗口滚动摘要
    """

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def get_session_summary(self, conversation_thread_id: str) -> str | None:
        """获取会话全局摘要。"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import Conversation
            from sqlalchemy import select

            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                result = await session.execute(
                    select(Conversation).where(
                        Conversation.conversation_thread_id == conversation_thread_id
                    )
                )
                conv = result.scalars().first()
                return conv.summary if conv else None
        except Exception as exc:
            logger.debug(f"get session summary failed: {exc}")
            return None

    async def update_session_summary(
        self, conversation_thread_id: str, summary: str, *, version: int | None = None
    ) -> None:
        """更新会话全局摘要。"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import Conversation
            from sqlalchemy import select

            db = get_database()
            async with db.session(uid=self._uid) as session:
                result = await session.execute(
                    select(Conversation).where(
                        Conversation.conversation_thread_id == conversation_thread_id
                    )
                )
                conv = result.scalars().first()
                if conv:
                    conv.summary = summary
                    conv.summary_version = (version or (conv.summary_version or 0) + 1)
                    from datetime import UTC, datetime

                    conv.summary_updated_at = datetime.now(UTC)
                    await session.commit()
        except Exception as exc:
            logger.debug(f"update session summary failed: {exc}")

    async def add_summary_node(
        self,
        *,
        conversation_thread_id: str,
        summary: str,
        start_message_seq: int,
        end_message_seq: int,
        parent_node_id: str | None = None,
    ) -> str:
        """添加一个摘要树节点。"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import ConversationSummaryNode

            node_id = uuid.uuid4().hex
            db = get_database()
            async with db.session(uid=self._uid) as session:
                node = ConversationSummaryNode(
                    id=node_id,
                    conversation_thread_id=conversation_thread_id,
                    parent_node_id=parent_node_id,
                    summary=summary,
                    start_message_seq=start_message_seq,
                    end_message_seq=end_message_seq,
                )
                session.add(node)
                await session.commit()
            return node_id
        except Exception as exc:
            logger.debug(f"add summary node failed: {exc}")
            return ""

    async def get_summary_nodes(
        self, conversation_thread_id: str
    ) -> list[dict[str, Any]]:
        """获取会话的所有摘要节点。"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import ConversationSummaryNode
            from sqlalchemy import select

            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                result = await session.execute(
                    select(ConversationSummaryNode)
                    .where(ConversationSummaryNode.conversation_thread_id == conversation_thread_id)
                    .order_by(ConversationSummaryNode.start_message_seq)
                )
                return [
                    {
                        "id": row.id,
                        "conversation_thread_id": row.conversation_thread_id,
                        "parent_node_id": row.parent_node_id,
                        "summary": row.summary,
                        "start_message_seq": row.start_message_seq,
                        "end_message_seq": row.end_message_seq,
                        "version": row.version,
                    }
                    for row in result.scalars().all()
                ]
        except Exception as exc:
            logger.debug(f"get summary nodes failed: {exc}")
            return []

    async def archive_session(self, conversation_thread_id: str) -> None:
        """归档会话。"""
        try:
            from datetime import UTC, datetime

            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import Conversation
            from sqlalchemy import select

            db = get_database()
            async with db.session(uid=self._uid) as session:
                result = await session.execute(
                    select(Conversation).where(
                        Conversation.conversation_thread_id == conversation_thread_id
                    )
                )
                conv = result.scalars().first()
                if conv:
                    conv.is_archived = True
                    conv.archived_at = datetime.now(UTC)
                    await session.commit()
        except Exception as exc:
            logger.debug(f"archive session failed: {exc}")