from __future__ import annotations

from agentportcore.engine.infrastructure.authz.audit import record_key_rotation
from agentportcore.engine.infrastructure.postgres.tenant_repository import tenant_repository


async def rotate_tenant_api_key(tenant_id: str, actor_uid: str | None) -> str:
    """7.10 轮换 tenant api_key: 生成新 key 写入 secondary 槽 (双 key 过渡期), 返回明文新 key (仅此一次)."""
    new_key = await tenant_repository.rotate_api_key(tenant_id)
    record_key_rotation(
        target=f"tenant:{tenant_id}:api_key",
        action="rotate",
        actor=actor_uid,
        tenant_id=tenant_id,
        metadata={"dual_key": True, "stage": "secondary_issued"},
    )
    return new_key


async def promote_tenant_api_key(tenant_id: str, actor_uid: str | None) -> None:
    """7.10 提升 secondary 为 primary 并清空 secondary, 旧 key 立即失效."""
    await tenant_repository.promote_api_key(tenant_id)
    record_key_rotation(
        target=f"tenant:{tenant_id}:api_key",
        action="promote",
        actor=actor_uid,
        tenant_id=tenant_id,
        metadata={"dual_key": False, "stage": "primary_promoted"},
    )
