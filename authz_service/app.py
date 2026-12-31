from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.authz.opa_client import OPAClient
from agentportcore.engine.infrastructure.authz.schema import OPA_POLICY, SPICEDB_SCHEMA
from agentportcore.engine.infrastructure.authz.spicedb_client import SpiceDBClient
from fastapi import Depends, FastAPI, Header, HTTPException, status
from loguru import logger

from .service import AuthzService
from .user_resolver import UserIdentity, make_pg_user_resolver

_authz_service: AuthzService | None = None
_service_token: str = ""


async def _get_service() -> AuthzService:
    if _authz_service is None:
        raise RuntimeError("authz service not initialized")
    return _authz_service


def _verify_token(authorization: str | None = Header(default=None)) -> None:
    if not _service_token:
        return
    expected = f"Bearer {_service_token}"
    if authorization != expected:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid service token")


async def _write_schema() -> None:
    s = get_settings()
    spicedb = SpiceDBClient(s.spicedb_http_url, token=s.spicedb_token, timeout=s.authz_service_timeout_seconds)
    try:
        await spicedb.write_schema(SPICEDB_SCHEMA)
        logger.info("[authz] SpiceDB schema written")
    finally:
        await spicedb.aclose()


async def _push_opa_policy() -> None:
    import httpx

    s = get_settings()
    # OPA 原生 PUT /v1/policies/<id> 装载策略 (无需挂载文件)
    url = f"{s.opa_url.rstrip('/')}/v1/policies/agentportcore.authz"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.put(url, content=OPA_POLICY, headers={"Content-Type": "text/plain"})
        if resp.status_code >= 400:
            logger.warning(f"[authz] push OPA policy HTTP {resp.status_code}: {resp.text[:200]}")
        else:
            logger.info("[authz] OPA policy pushed")
    except Exception as exc:
        logger.warning(f"[authz] push OPA policy skipped (opa unavailable): {exc}")


async def _retry_provision(
    label: str,
    coro_fn: Callable[[], Awaitable[Any]],
    *,
    attempts: int,
    base_delay: float,
) -> tuple[bool, Any]:
    """启动期幂等任务退避重试。

    authz 与 SpiceDB/OPA 可能同时启动，单次调用在依赖未就绪时会瞬态失败；
    若仅捕获并跳过，SpiceDB schema 将永不写入，后续所有 grant 都被拒绝。
    schema 写入与全量同步均幂等，故重试至成功（或达到上限）是安全的。
    """
    last_exc: Exception | None = None
    for i in range(attempts):
        try:
            return True, await coro_fn()
        except Exception as exc:
            last_exc = exc
            delay = min(base_delay * (2 ** i), 10.0)
            logger.warning(
                f"[authz] {label} attempt {i + 1}/{attempts} failed: {exc}; "
                f"retry in {delay:.1f}s"
            )
            await asyncio.sleep(delay)
    logger.error(f"[authz] {label} failed permanently after {attempts} attempts: {last_exc}")
    return False, None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _authz_service, _service_token
    s = get_settings()
    _service_token = s.authz_service_token or os.getenv("AUTHZ_SERVICE_TOKEN", "")
    spicedb = SpiceDBClient(
        s.spicedb_http_url, token=s.spicedb_token, timeout=s.authz_service_timeout_seconds
    )
    opa = OPAClient(s.opa_url, policy_path=s.opa_policy_path, timeout=2.0)
    _authz_service = AuthzService(
        spicedb=spicedb,
        opa=opa,
        user_resolver=make_pg_user_resolver(),
        default_abac_mode=s.authz_service_abac_mode,
    )
    schema_ok, _ = await _retry_provision(
        "write_schema", _write_schema, attempts=10, base_delay=1.0
    )
    await _push_opa_policy()
    if schema_ok and getattr(s, "authz_service_startup_full_sync", True):
        from .sync import full_sync_to_spicedb

        ok, stats = await _retry_provision(
            "startup_full_sync", full_sync_to_spicedb, attempts=5, base_delay=1.0
        )
        if ok and stats is not None:
            logger.info(f"[authz] startup full sync done: {stats}")
    if not schema_ok:
        logger.error(
            "[authz] SpiceDB schema missing after retries; grants will be rejected "
            "until POST /v1/admin/schema succeeds"
        )
    # 权限矩阵动态化: 加载表化矩阵到内存 (失败回退代码常量), 启动跨实例刷新监听,
    # 使 authz-service 侧的 system_action_allowed / abac_risk_gate 与 engine 侧一致.
    try:
        from agentportcore.engine.infrastructure.authz.matrix_store import (
            matrix_store,
            start_matrix_refresh_listener,
        )

        await matrix_store.refresh()
        await start_matrix_refresh_listener()
    except Exception as exc:
        logger.debug(f"[authz] matrix store init skipped (fallback to code constants): {exc}")
    yield
    await spicedb.aclose()
    await opa.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="AgentPortCore Authz Service", version="0.1.0", lifespan=lifespan)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    auth = Depends(_verify_token)

    @app.post("/v1/authz/check", dependencies=[auth])
    async def check(body: dict[str, Any], svc: AuthzService = Depends(_get_service)) -> dict[str, Any]:
        return await svc.check(
            body["resource_type"], body["resource_id"], body["uid"], body["action"],
            tenant_id=body.get("tenant_id", ""), group_ids=body.get("group_ids"),
            abac_mode=body.get("abac_mode", ""),
            acting_agent_id=body.get("acting_agent_id", ""),
            mfa_verified=bool(body.get("mfa_verified", False)),
        )

    @app.post("/v1/authz/bulk_check", dependencies=[auth])
    async def bulk_check(body: dict[str, Any], svc: AuthzService = Depends(_get_service)) -> dict[str, Any]:
        return await svc.bulk_check(
            body["resource_type"], body["resource_ids"], body["uid"], body["action"],
            tenant_id=body.get("tenant_id", ""), group_ids=body.get("group_ids"),
            abac_mode=body.get("abac_mode", ""),
            acting_agent_id=body.get("acting_agent_id", ""),
            mfa_verified=bool(body.get("mfa_verified", False)),
        )

    @app.post("/v1/authz/system_check", dependencies=[auth])
    async def system_check(body: dict[str, Any], svc: AuthzService = Depends(_get_service)) -> dict[str, Any]:
        return await svc.system_check(body["uid"], body["action"])

    @app.post("/v1/authz/relationships/write", dependencies=[auth])
    async def rel_write(body: dict[str, Any], svc: AuthzService = Depends(_get_service)) -> dict[str, str]:
        await svc.grant(
            body["resource_type"], body["resource_id"], body["subject_type"],
            body["subject_id"], body["role"],
        )
        return {"status": "ok"}

    @app.post("/v1/authz/relationships/delete", dependencies=[auth])
    async def rel_delete(body: dict[str, Any], svc: AuthzService = Depends(_get_service)) -> dict[str, str]:
        await svc.revoke(
            body["resource_type"], body["resource_id"], body["subject_type"], body["subject_id"]
        )
        return {"status": "ok"}

    @app.get("/v1/authz/permissions", dependencies=[auth])
    async def permissions(
        resource_type: str, resource_id: str, svc: AuthzService = Depends(_get_service)
    ) -> list[dict]:
        return await svc.list_permissions(resource_type, resource_id)

    @app.get("/v1/authz/user_access", dependencies=[auth])
    async def user_access(
        uid: str, resource_type: str, tenant_id: str, svc: AuthzService = Depends(_get_service)
    ) -> list[dict]:
        return await svc.user_access(uid, resource_type, tenant_id)

    @app.post("/v1/admin/schema", dependencies=[auth])
    async def admin_schema() -> dict[str, str]:
        await _write_schema()
        return {"status": "ok"}

    @app.post("/v1/admin/sync", dependencies=[auth])
    async def admin_sync() -> dict[str, Any]:
        from .sync import full_sync_to_spicedb

        stats = await full_sync_to_spicedb()
        return {"status": "ok", "stats": stats}

    return app