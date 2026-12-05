"""MinIO 对象存储统一授权入口 (P2-a).

resource_id 约定: "{bucket}/{prefix}" (方案 7.3.8 桶 / 前缀级粒度, 避免单对象 tuple 爆炸).
分隔符用 "/" 而非 ":": SpiceDB object_id 正则 `[a-zA-Z0-9/_|-=+]+` 不允许冒号,
用 ":" 会导致 write / check / read 三接口全部 400, 授权链路失效.
前缀包含语义: 授予某前缀 => 其下所有子路径 / 对象均继承, 由 prefix_chain 展开祖先链判定.
所有检查 fail-close: 无 uid / 解析失败 / 无权限 => 403, 不静默放行.
内部服务账号白名单绕过与 kb 鉴权保持一致 (审计归因 resource_type=minio).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException, status

if TYPE_CHECKING:
    pass

RESOURCE_TYPE_MINIO = "minio"


def minio_resource_id(bucket: str, prefix: str) -> str:
    prefix = (prefix or "").strip("/")
    return f"{bucket}/{prefix}"


def prefix_chain(key: str) -> list[str]:
    """返回对象 key 的所有祖先前缀 (从直接父目录到顶层, 不含对象名本身).

    'uploads/general/20261128/a.png' -> ['uploads/general/20261128', 'uploads/general', 'uploads']
    'a.png' -> []
    """
    key = (key or "").lstrip("/")
    if "/" not in key:
        return []
    parts = key.split("/")[:-1]
    chain: list[str] = []
    for i in range(len(parts), 0, -1):
        chain.append("/".join(parts[:i]))
    return chain


async def _is_trusted_minio(uid: str, capability: str, resource_id: str) -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        if uid not in (settings.internal_service_uids or []):
            return False
        if capability not in (settings.internal_service_allowed_capabilities or []):
            return False
    except Exception:
        return False
    try:
        from agentportcore.engine.infrastructure.audit.audit_logger import audit_logger

        audit_logger.log(
            action="internal_service_bypass",
            resource_type=RESOURCE_TYPE_MINIO,
            resource_id=resource_id,
            actor_id=uid,
            metadata={"capability": capability, "scope_granted": capability},
            is_security_event=True,
        )
    except Exception:
        pass
    return True


def _forbid(detail: str = "minio access denied") -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


async def require_minio_access(resource_id: str, uid: str, *, capability: str) -> None:
    """对精确 resource_id (bucket/prefix) 鉴权, fail-close."""
    if await _is_trusted_minio(uid, capability, resource_id):
        return
    if not uid or uid == "default-user":
        raise _forbid()
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter
    from agentportcore.engine.server.deps.knowledge_auth import _resolve_user_group_ids, _resolve_user_tenant

    tenant_id = await _resolve_user_tenant(uid)
    if not tenant_id:
        raise _forbid()
    group_ids = await _resolve_user_group_ids(uid, tenant_id)
    ok = await get_permission_adapter().authorize(
        RESOURCE_TYPE_MINIO, resource_id, uid, action=capability, tenant_id=tenant_id, group_ids=group_ids
    )
    if not ok:
        raise _forbid()


async def require_minio_key_access(bucket: str, key: str, uid: str, *, capability: str) -> None:
    """对对象 key 做前缀包含判定: 任一祖先前缀授权即放行 (fail-close)."""
    if not uid or uid == "default-user":
        raise _forbid()
    chain = prefix_chain(key) or [""]
    if await _is_trusted_minio(uid, capability, f"{bucket}:{chain[0]}"):
        return
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter
    from agentportcore.engine.server.deps.knowledge_auth import _resolve_user_group_ids, _resolve_user_tenant

    tenant_id = await _resolve_user_tenant(uid)
    if not tenant_id:
        raise _forbid()
    group_ids = await _resolve_user_group_ids(uid, tenant_id)
    adapter = get_permission_adapter()
    for pref in chain:
        rid = minio_resource_id(bucket, pref)
        ok = await adapter.authorize(
            RESOURCE_TYPE_MINIO, rid, uid, action=capability, tenant_id=tenant_id, group_ids=group_ids
        )
        if ok:
            return
    raise _forbid()


async def grant_minio_owner(bucket: str, prefix: str, uid: str) -> None:
    """对象 / 前缀注册即纳管: 上传成功后对上传者授予该前缀 owner (可读 / 写 / 删 / 分享).

    授权失败仅告警不阻断上传 (主流程可用性优先), 后续读取仍受 fail-close 保护.
    """
    if not uid or uid == "default-user":
        return
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter
    from agentportcore.engine.server.deps.knowledge_auth import _resolve_user_tenant
    from loguru import logger

    tenant_id = await _resolve_user_tenant(uid)
    if not tenant_id:
        return
    try:
        await get_permission_adapter().grant(
            resource_type=RESOURCE_TYPE_MINIO,
            resource_id=minio_resource_id(bucket, prefix),
            subject_type="user",
            subject_id=uid,
            role="owner",
            tenant_id=tenant_id,
        )
    except Exception as exc:
        logger.warning(f"grant_minio_owner failed (bucket={bucket}, prefix={prefix}, uid={uid}): {exc}")


async def filter_minio_prefixes(bucket: str, prefixes: list[str], uid: str) -> set[str]:
    """返回 uid 可读的前缀集合 (resource_id 形式). 前缀包含判定由调用方结合 prefix_chain 完成."""
    if not uid or uid == "default-user":
        return set()
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter
    from agentportcore.engine.server.deps.knowledge_auth import _resolve_user_group_ids, _resolve_user_tenant

    tenant_id = await _resolve_user_tenant(uid)
    if not tenant_id:
        return set()
    group_ids = await _resolve_user_group_ids(uid, tenant_id)
    rids = [minio_resource_id(bucket, p) for p in prefixes]
    allowed = await get_permission_adapter().filter_readable(
        RESOURCE_TYPE_MINIO, rids, uid, action="read", tenant_id=tenant_id, group_ids=group_ids
    )
    return set(allowed)