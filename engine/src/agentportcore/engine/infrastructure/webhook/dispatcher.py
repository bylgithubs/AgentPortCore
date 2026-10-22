from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid

import httpx
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
from agentportcore.engine.infrastructure.postgres.database import db_manager, utc_now
from agentportcore.engine.infrastructure.postgres.models import RunWebhookDelivery, RunWebhookSubscription
from loguru import logger


async def list_active_subscriptions(event_type: str | None = None) -> list[RunWebhookSubscription]:
    from sqlalchemy import select

    async with db_manager.read_session() as db:
        result = await db.execute(select(RunWebhookSubscription).where(RunWebhookSubscription.is_active.is_(True)))
        subs = result.scalars().all()
        if event_type:
            subs = [s for s in subs if event_type in (s.event_types or [])]
        return subs


async def deliver_webhook(sub: RunWebhookSubscription, *, run_id: str, event_type: str, payload: dict) -> str:
    delivery_id = uuid.uuid4().hex

    body = json.dumps(
        {
            "event": event_type,
            "run_id": run_id,
            "timestamp": utc_now().isoformat(),
            "data": payload,
        },
        default=str,
    )

    headers = {"Content-Type": "application/json", "X-Webhook-Event": event_type, "X-Webhook-Delivery-ID": delivery_id}

    if sub.secret:
        signature = hmac.new(sub.secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        headers["X-Webhook-Signature"] = f"sha256={signature}"

    response_code = None
    error_msg = None
    success = False
    for attempt in range(1, 4):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(sub.url, content=body, headers=headers)
                response_code = resp.status_code
                if 200 <= resp.status_code < 300:
                    success = True
                    break
                error_msg = f"HTTP {resp.status_code}"
        except httpx.TimeoutException:
            error_msg = "timeout"
        except httpx.RequestError as exc:
            error_msg = str(exc)

        await asyncio.sleep(1 * attempt)

    async with db_manager.session() as db:
        delivery = RunWebhookDelivery(
            id=delivery_id,
            subscription_id=sub.id,
            run_id=run_id,
            event_type=event_type,
            payload_json=json.loads(body),
            attempt=attempt,
            status="delivered" if success else "failed",
            response_code=response_code,
            error_message=error_msg,
        )
        db.add(delivery)

    if not success:
        logger.warning(f"webhook delivery failed: id={delivery_id}, sub={sub.id}, error={error_msg}")
    return delivery_id


async def dispatch_event(run_id: str, event_type: str, payload: dict) -> int:
    subs = await list_active_subscriptions(event_type)
    if not subs:
        return 0
    for sub in subs:
        safe_create_task(
            deliver_webhook(sub, run_id=run_id, event_type=event_type, payload=payload),
            name=f"webhook:{sub.id}:{event_type}",
        )
    return len(subs)
