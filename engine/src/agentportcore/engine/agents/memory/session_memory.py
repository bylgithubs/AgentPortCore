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
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import Conversation
            from sqlalchemy import select

            db = db_manager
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
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import Message
            from sqlalchemy import select

            db = db_manager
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

    async def build_session_context(
        self,
        conversation_thread_id: str,
        *,
        recent_limit: int | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        """构建会话上下文：全局摘要 + 最近消息 + 摘要节点。

        若提供 query，则对摘要节点做向量召回，返回与 query 最相关的 top_k 个节点。
        """
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        limit = recent_limit if recent_limit is not None else settings.memory_session_recent_window

        summary = await self.get_session_summary(conversation_thread_id)
        recent = await self.get_recent_messages(conversation_thread_id, limit=limit)

        if query and settings.memory_session_vector_top_k > 0:
            relevant_nodes = await self._vector_search_nodes(
                conversation_thread_id, query, settings.memory_session_vector_top_k
            )
            if not relevant_nodes:
                relevant_nodes = await self.get_summary_nodes(conversation_thread_id)
        else:
            relevant_nodes = await self.get_summary_nodes(conversation_thread_id)

        return {
            "conversation_thread_id": conversation_thread_id,
            "summary": summary,
            "recent_messages": recent,
            "summary_nodes": relevant_nodes,
        }

    async def _vector_search_nodes(
        self, conversation_thread_id: str, query: str, top_k: int
    ) -> list[dict[str, Any]]:
        """对会话摘要节点做向量召回。"""
        try:
            from agentportcore.engine.application.deps import embeddings
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            embs = await embeddings.embed([query])
            if not embs:
                return []
            qvec = [float(v) for v in embs[0]]

            db = db_manager
            async with db.read_session(uid=self._uid) as session:
                result = await session.execute(
                    text(
                        """
                        SELECT id, summary, level, position,
                               1 - (embedding <=> CAST(:qvec AS vector)) AS score
                        FROM conversation_summary_nodes
                        WHERE conversation_thread_id = :tid
                          AND embedding IS NOT NULL
                        ORDER BY embedding <=> CAST(:qvec AS vector)
                        LIMIT :limit
                        """
                    ),
                    {"qvec": str(qvec), "tid": conversation_thread_id, "limit": top_k},
                )
                rows = result.mappings().all()
                return [
                    {
                        "id": r["id"],
                        "summary": r["summary"],
                        "level": r["level"],
                        "position": r["position"],
                        "score": r["score"],
                    }
                    for r in rows
                ]
        except Exception as exc:
            logger.debug(f"vector search nodes failed: {exc}")
            return []

    async def update_summary_tree(
        self, conversation_thread_id: str, messages: list[dict[str, Any]]
    ) -> None:
        """增量更新摘要树：对新消息批量生成叶子节点，超阈值时合并为内部节点。"""
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        branch_factor = settings.memory_summary_branch_factor
        threshold = settings.memory_window_summary_threshold

        if not messages:
            return

        try:
            existing_nodes = await self.get_summary_nodes(conversation_thread_id)
            leaf_count = sum(1 for n in existing_nodes if n["node_type"] == "leaf")
            position = leaf_count

            for msg in messages:
                content = msg.get("content", "")
                if not content:
                    continue
                await self.add_summary_node(
                    conversation_thread_id=conversation_thread_id,
                    summary=content[:500],
                    node_type="leaf",
                    message_id=msg.get("id"),
                    level=0,
                    position=position,
                )
                position += 1

            if position >= threshold and position % branch_factor == 0:
                try:
                    from agentportcore.engine.application import deps

                    llm = deps.llm_gateway
                    recent_text = "\n".join(
                        f"[{m.get('role', 'user')}] {m.get('content', '')}"
                        for m in messages[-branch_factor:]
                    )
                    response = await llm.chat(
                        messages=[
                            {"role": "system", "content": "请将以下对话摘要为一段话，不超过200字。"},
                            {"role": "user", "content": recent_text},
                        ],
                        model=settings.memory_summary_llm_model or settings.default_llm_model,
                        temperature=0.2,
                    )

                    from agentportcore.engine.agents.memory._llm_text import extract_llm_text

                    summary_text = extract_llm_text(response).strip()[:500]
                    if summary_text:
                        await self.add_summary_node(
                            conversation_thread_id=conversation_thread_id,
                            summary=summary_text,
                            node_type="internal",
                            level=1,
                            position=position // branch_factor,
                        )
                        await self.update_session_summary(conversation_thread_id, summary_text)
                except Exception as exc:
                    logger.debug(f"summary tree LLM merge failed: {exc}")
        except Exception as exc:
            logger.debug(f"update_summary_tree failed: {exc}")

    async def update_session_summary(
        self, conversation_thread_id: str, summary: str, *, version: int | None = None
    ) -> None:
        """更新会话全局摘要。"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import Conversation
            from sqlalchemy import select

            db = db_manager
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
        node_type: str = "turn",
        parent_id: str | None = None,
        message_id: int | None = None,
        level: int = 0,
        position: int = 0,
    ) -> str:
        """添加一个摘要树节点。"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import ConversationSummaryNode

            node_id = uuid.uuid4().hex
            db = db_manager
            async with db.session(uid=self._uid) as session:
                node = ConversationSummaryNode(
                    id=node_id,
                    conversation_thread_id=conversation_thread_id,
                    parent_id=parent_id,
                    node_type=node_type,
                    message_id=message_id,
                    level=level,
                    position=position,
                    summary=summary,
                    token_count=len(summary) // 4,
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
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import ConversationSummaryNode
            from sqlalchemy import select

            db = db_manager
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
                        "summary": row.summary,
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

            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import Conversation
            from sqlalchemy import select

            db = db_manager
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

    async def archive_idle_sessions(self) -> int:
        """归档空闲超过 memory_archive_after_idle_hours 的会话，返回归档数。"""
        from datetime import UTC, datetime, timedelta

        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        idle_hours = settings.memory_archive_after_idle_hours
        cutoff = datetime.now(UTC) - timedelta(hours=idle_hours)

        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import Conversation
            from sqlalchemy import select

            db = db_manager
            async with db.session(uid=self._uid) as session:
                result = await session.execute(
                    select(Conversation).where(
                        Conversation.is_archived == False,
                        Conversation.updated_at < cutoff,
                    )
                )
                convs = result.scalars().all()
                now = datetime.now(UTC)
                for conv in convs:
                    conv.is_archived = True
                    conv.archived_at = now
                await session.commit()
                return len(convs)
        except Exception as exc:
            logger.debug(f"archive_idle_sessions failed: {exc}")
            return 0