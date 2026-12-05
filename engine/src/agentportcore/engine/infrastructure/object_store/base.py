from __future__ import annotations

from typing import BinaryIO, Protocol, runtime_checkable


def get_tenant_prefix() -> str:
    """返回当前请求的对象存储租户前缀 (如 "tenant/default/"), 无上下文 / 开关关闭时返回空串.

    与 MinioObjectStore._tenant_key 同源, 供需要把 store.list 返回的物理 key
    (带 tenant 前缀) 还原为逻辑 key (与上传 / 授权使用的 key 一致) 的调用方复用,
    避免权限过滤时因前缀不一致导致误判 (fail-close 后列表为空).
    """
    try:
        from agentportcore.engine.config.settings import get_settings

        if not get_settings().object_store_tenant_prefix_enabled:
            return ""
        from agentportcore.engine.server.middleware import current_tenant

        tenant = current_tenant.get()
    except Exception:
        return ""
    tid = getattr(tenant, "tenant_id", None)
    return f"tenant/{tid}/" if tid else ""


@runtime_checkable
class ObjectStorePort(Protocol):
    async def put(self, key: str, data: bytes) -> str: ...
    async def stream_put(self, key: str, stream: BinaryIO, size: int | None = None) -> str: ...
    async def get(self, key: str) -> bytes | None: ...
    async def delete(self, key: str) -> None: ...
    async def exists(self, key: str) -> bool: ...
    async def size(self, key: str) -> int: ...