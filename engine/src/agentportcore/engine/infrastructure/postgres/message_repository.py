from __future__ import annotations

from agentportcore.engine.domain.ports.message_repository import ConversationRepositoryPort, MessageRepositoryPort


class PostgresMessageRepository(MessageRepositoryPort):
    def __init__(self) -> None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager

        self._db = db_manager

    async def list_by_thread(self, thread_id: str) -> list[dict]:
        from agentportcore.engine.infrastructure.postgres.models import Message
        from sqlalchemy import select

        async with self._db.read_session() as db:
            result = await db.execute(
                select(Message).where(Message.conversation_thread_id == thread_id).order_by(Message.created_at.asc())
            )
            return [self._to_dict(m) for m in result.scalars().all()]

    async def create(
        self,
        *,
        thread_id: str,
        role: str,
        content: str,
        content_blocks: list[dict] | None = None,
        extra_metadata: dict | None = None,
    ) -> dict:
        from agentportcore.engine.infrastructure.postgres.models import Message

        async with self._db.session() as db:
            msg = Message(
                conversation_thread_id=thread_id,
                role=role,
                content=content,
                content_blocks=content_blocks or [],
                extra_metadata=extra_metadata or {},
            )
            db.add(msg)
            await db.flush()
            return self._to_dict(msg)

    @staticmethod
    def _to_dict(msg: object) -> dict:
        return {
            "id": msg.id,
            "conversation_thread_id": msg.conversation_thread_id,
            "role": msg.role,
            "content": msg.content,
            "content_blocks": msg.content_blocks or [],
            "extra_metadata": msg.extra_metadata or {},
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
        }

    async def delete(self, message_id: int) -> bool:
        from agentportcore.engine.infrastructure.postgres.models import Message
        from sqlalchemy import delete

        async with self._db.session() as db:
            result = await db.execute(delete(Message).where(Message.id == message_id))
            return (result.rowcount or 0) > 0

    async def delete_from(self, thread_id: str, message_id: int) -> int:
        from agentportcore.engine.infrastructure.postgres.models import Message
        from sqlalchemy import delete

        async with self._db.session() as db:
            result = await db.execute(
                delete(Message).where(
                    Message.conversation_thread_id == thread_id,
                    Message.id >= message_id,
                )
            )
            return result.rowcount or 0


class PostgresConversationRepository(ConversationRepositoryPort):
    def __init__(self) -> None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager

        self._db = db_manager

    async def create(self, *, thread_id: str, uid: str, project_id: int, title: str | None = None) -> None:
        from agentportcore.engine.infrastructure.postgres.models import Conversation

        async with self._db.session() as db:
            conv = Conversation(
                conversation_thread_id=thread_id,
                uid=uid,
                project_id=project_id,
                title=title,
            )
            db.add(conv)

    async def get(self, thread_id: str) -> dict | None:
        from agentportcore.engine.infrastructure.postgres.models import Conversation
        from sqlalchemy import select

        async with self._db.read_session() as db:
            result = await db.execute(select(Conversation).where(Conversation.conversation_thread_id == thread_id))
            conv = result.scalar_one_or_none()
            if conv is None:
                return None
            return {
                "conversation_thread_id": conv.conversation_thread_id,
                "uid": conv.uid,
                "project_id": conv.project_id,
                "title": conv.title,
                "created_at": conv.created_at.isoformat() if conv.created_at else None,
            }

    async def update_title(self, thread_id: str, title: str) -> bool:
        from agentportcore.engine.infrastructure.postgres.models import Conversation
        from sqlalchemy import select

        async with self._db.session() as db:
            result = await db.execute(select(Conversation).where(Conversation.conversation_thread_id == thread_id))
            conv = result.scalar_one_or_none()
            if conv is None:
                return False
            conv.title = title[:512]
            return True

    async def update_pinned(self, thread_id: str, pinned: bool) -> bool:
        from agentportcore.engine.infrastructure.postgres.models import Conversation
        from sqlalchemy import select

        from datetime import datetime, timezone

        async with self._db.session() as db:
            result = await db.execute(select(Conversation).where(Conversation.conversation_thread_id == thread_id))
            conv = result.scalar_one_or_none()
            if conv is None:
                return False
            conv.is_pinned = bool(pinned)
            conv.pinned_at = datetime.now(timezone.utc) if pinned else None
            return True