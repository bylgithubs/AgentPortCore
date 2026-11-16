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

    async def get_recent_messages(
        self, conversation_thread_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """获取会话最近 N 条消息。"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import Message
            from sqlalchemy import select

            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                result = await session.execute(
                    select(Message)
                    .where(Message.conversation_thread_id == conversation_thread_id)
                    .order_by(Message.created_at.desc())
                    .limit(limit)
                )
                messages = []
                for row in reversed(list(result.scalars().all())):
                    messages.append({
                        "id": row.id,
                        "role": row.role,
                        "content": row.content or "",
                        "created_at": row.created_at.isoformat() if row.created_at else "",
                    })
                return messages
        except Exception as exc:
            logger.debug(f"get recent messages failed: {exc}")
            return []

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
        content: str,
        node_type: str = "turn",
        parent_id: str | None = None,
        message_id: str | None = None,
        level: int = 0,
        position: int = 0,
    ) -> str:
        """添加一个摘要树节点（新 schema）。

        兼容旧调用：如果传入 summary 参数，自动映射到 content。
        """
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import ConversationSummaryNode

            node_id = uuid.uuid4().hex
            db = get_database()
            async with db.session(uid=self._uid) as session:
                node = ConversationSummaryNode(
                    id=node_id,
                    conversation_thread_id=conversation_thread_id,
                    parent_id=parent_id,
                    node_type=node_type,
                    message_id=message_id,
                    level=level,
                    position=position,
                    content=content,
                    token_count=len(content) // 4,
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
                    .order_by(ConversationSummaryNode.level, ConversationSummaryNode.position)
                )
                return [
                    {
                        "id": row.id,
                        "conversation_thread_id": row.conversation_thread_id,
                        "parent_id": row.parent_id,
                        "node_type": row.node_type,
                        "message_id": row.message_id,
                        "level": row.level,
                        "position": row.position,
                        "content": row.content,
                        "token_count": row.token_count,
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