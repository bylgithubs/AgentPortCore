from __future__ import annotations

import uuid

from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import RunWebhookSubscription


async def create_subscription(
    *,
    uid: str,
    url: str,
    event_types: list[str],
    secret: str | None = None,
) -> str:
    from loguru import logger

    sub_id = uuid.uuid4().hex
    async with db_manager.session() as db:
        sub = RunWebhookSubscription(
            id=sub_id,
            uid=uid,
            url=url,
            event_types=event_types,
            secret=secret,
            is_active=True,
        )
        db.add(sub)
    logger.info(f"webhook subscription created: id={sub_id}, uid={uid}, url={url}, events={event_types}")
    return sub_id


async def delete_subscription(sub_id: str, uid: str) -> bool:
    from sqlalchemy import select

    async with db_manager.session() as db:
        result = await db.execute(
            select(RunWebhookSubscription).where(RunWebhookSubscription.id == sub_id, RunWebhookSubscription.uid == uid)
        )
        sub = result.scalar_one_or_none()
        if sub is None:
            return False
        sub.is_active = False
        return True
