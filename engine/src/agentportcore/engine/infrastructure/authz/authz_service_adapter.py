from __future__ import annotations

from typing import Any

import httpx
from agentportcore.engine.domain.ports.acl import ACLPort, ResourceAccess
from loguru import logger

from .audit import reason_to_layer, record_authz_deny, record_authz_grant, record_authz_revoke
from .cache import TTLCache
from .cache_invalidation import publish_authz_cache_invalidation, subscribe_authz_cache_invalidation
from .delegation import get_delegation, get_mfa_verified
from .errors import AuthzUpstreamError


class AuthzServiceAdapter(ACLPort):
    """SDK 适配器: 实现 PermissionPort, 经 HTTP 调用独立 authz-service (7.5.1 / 7.17).

    - 端口方法签名不变 → 领域/应用层零改动;
    - 本地缓存 (TTL LRU) 降低网络跳数, grant/revoke 后全量失效;
    - fail-close: 网络/上游异常 → 拒绝 (authorize=False / filter=[]) 并记安全违规;
    - 影子验证 (可选): 同时调 PG 适配器对比, 不一致仅告警不切流 (7.16.3).
    """

    def __init__(
        self,
        base_url: str,
        token: str = "",
        timeout: float = 3.0,
        *,
        cache: TTLCache | None = None,
        cache_enabled: bool = True,
        shadow_adapter: Any = None,
        abac_mode: str = "off",
        fail_open: bool = False,
        bypass_actions: list[str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._client = client or httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout)
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._owned = client is None
        self._cache = cache if cache is not None else TTLCache(max_size=10000, ttl_seconds=60)
        self._cache_enabled = cache_enabled
        self._shadow = shadow_adapter
        self._abac_mode = abac_mode
        self._fail_open = fail_open
        self._bypass_actions = set(bypass_actions or [])
        self._sub_started = False

    async def aclose(self) -> None:
        if self._owned:
            await self._client.aclose()

    @property
    def cache(self) -> TTLCache:
        """暴露底层缓存供 user_sync 等外部模块失效 (7.17.4)."""
        return self._cache

    async def _ensure_cache_subscription(self) -> None:
        """懒启动跨实例缓存失效订阅 (7.17.4), 首次异步调用触发, 幂等."""
        if self._sub_started:
            return
        self._sub_started = True
        try:
            await subscribe_authz_cache_invalidation(self._cache)
        except Exception as exc:
            logger.debug(f"[authz] start cache subscription failed (no multi-instance invalidation): {exc}")

    # ── 内部 HTTP ──────────────────────────────────────────────
    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = await self._client.post(path, json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise AuthzUpstreamError(f"authz-service {path} failed: {exc}") from exc
        if resp.status_code >= 400:
            raise AuthzUpstreamError(f"authz-service {path} HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            return resp.json()
        except ValueError as exc:
            raise AuthzUpstreamError(f"authz-service {path} non-json: {exc}") from exc

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            resp = await self._client.get(path, params=params, headers=self._headers)
        except httpx.HTTPError as exc:
            raise AuthzUpstreamError(f"authz-service {path} failed: {exc}") from exc
        if resp.status_code >= 400:
            raise AuthzUpstreamError(f"authz-service {path} HTTP {resp.status_code}: {resp.text[:200]}")
        return resp.json()

    @staticmethod
    def _cache_key(prefix: str, **kw: Any) -> str:
        return prefix + ":" + "|".join(f"{k}={kw[k]}" for k in sorted(kw))

    # ── PermissionPort ─────────────────────────────────────────
    async def authorize(
        self,
        resource_type: str,
        resource_id: str,
        uid: str,
        *,
        action: str = "read",
        tenant_id: str = "",
        group_ids: list[str] | None = None,
    ) -> bool:
        await self._ensure_cache_subscription()
        # 7.18 委托上下文: acting_agent_id 存在时走 Agent 两步校验 (uid 即 delegator_uid)
        _, acting_agent_id = get_delegation()
        acting_agent_id = acting_agent_id or ""
        mfa_verified = get_mfa_verified()
        # 7.17.3: 高安全动作绕过本地缓存直查, 避免缓存窗口内越权
        bypass_cache = action in self._bypass_actions
        key = self._cache_key(
            "chk", rt=resource_type, rid=resource_id, uid=uid, act=action,
            tid=tenant_id, gids=",".join(sorted(group_ids or [])), ag=acting_agent_id,
            mf=mfa_verified,
        )
        if self._cache_enabled and not bypass_cache:
            try:
                cached = self._cache.get(key)
            except Exception as exc:
                logger.warning(f"[authz] cache get failed, degrade to upstream: {exc}")
                cached = None
            if cached is not None:
                return bool(cached)
        body = {
            "resource_type": resource_type,
            "resource_id": resource_id,
            "uid": uid,
            "action": action,
            "tenant_id": tenant_id,
            "group_ids": group_ids,
            "abac_mode": self._abac_mode,
            "acting_agent_id": acting_agent_id,
            "mfa_verified": mfa_verified,
        }
        reason = ""
        try:
            data = await self._post("/v1/authz/check", body)
            allowed = bool(data.get("allow", False))
            if not allowed:
                reason = data.get("reason", "")
        except AuthzUpstreamError as exc:
            if self._fail_open:
                logger.warning(f"[authz] authorize fail-open degraded (dev, 7.7.6): {exc}")
                record_authz_deny(
                    resource_type=resource_type, resource_id=resource_id, uid=uid,
                    action=action, tenant_id=tenant_id, layer="infra",
                    reason="fail_open_degraded",
                    delegator_uid=uid, acting_agent_id=acting_agent_id,
                )
                return True
            logger.error(f"[authz] authorize fail-close: {exc}")
            record_authz_deny(
                resource_type=resource_type, resource_id=resource_id, uid=uid,
                action=action, tenant_id=tenant_id, layer="infra",
                reason="authz_service_unavailable",
                delegator_uid=uid, acting_agent_id=acting_agent_id,
            )
            return False
        if not allowed:
            record_authz_deny(
                resource_type=resource_type, resource_id=resource_id, uid=uid,
                action=action, tenant_id=tenant_id,
                layer=reason_to_layer(reason), reason=reason,
                delegator_uid=uid, acting_agent_id=acting_agent_id,
            )
        if self._cache_enabled and not bypass_cache:
            try:
                self._cache.set(key, allowed)
            except Exception as exc:
                logger.warning(f"[authz] cache set failed, ignored: {exc}")
        if self._shadow is not None:
            await self._shadow_compare("authorize", body, allowed)
        return allowed

    async def filter_readable(
        self,
        resource_type: str,
        resource_ids: list[str],
        uid: str,
        *,
        tenant_id: str = "",
        group_ids: list[str] | None = None,
        action: str = "read",
    ) -> list[str]:
        await self._ensure_cache_subscription()
        if not resource_ids:
            return []
        # 7.18 委托上下文透传: acting_agent_id 存在时 bulk_check 走 Agent 两步校验
        _, acting_agent_id = get_delegation()
        acting_agent_id = acting_agent_id or ""
        mfa_verified = get_mfa_verified()
        body = {
            "resource_type": resource_type,
            "resource_ids": resource_ids,
            "uid": uid,
            "action": action,
            "tenant_id": tenant_id,
            "group_ids": group_ids,
            "abac_mode": self._abac_mode,
            "acting_agent_id": acting_agent_id,
            "mfa_verified": mfa_verified,
        }
        try:
            data = await self._post("/v1/authz/bulk_check", body)
            allowed = list(data.get("allowed", []) or [])
        except AuthzUpstreamError as exc:
            if self._fail_open:
                logger.warning(f"[authz] filter_readable fail-open degraded (dev, 7.7.6): {exc}")
                return list(resource_ids)
            logger.error(f"[authz] filter_readable fail-close: {exc}")
            return []
        if self._shadow is not None:
            await self._shadow_compare("filter_readable", body, allowed)
        return [rid for rid in resource_ids if rid in set(allowed)]

    async def grant(
        self,
        resource_type: str,
        resource_id: str,
        subject_type: str,
        subject_id: str,
        role: str,
        *,
        tenant_id: str,
    ) -> None:
        body = {
            "resource_type": resource_type,
            "resource_id": resource_id,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "role": role,
            "tenant_id": tenant_id,
        }
        # 影子期双写: 先写 PG (源), 再写 authz-service (7.16.3), 保证源数据不丢
        if self._shadow is not None:
            try:
                await self._shadow.grant(
                    resource_type, resource_id, subject_type, subject_id, role, tenant_id=tenant_id
                )
            except Exception as exc:
                logger.error(f"[authz] shadow grant to PG failed: {exc}")
        try:
            await self._post("/v1/authz/relationships/write", body)
        except AuthzUpstreamError as exc:
            logger.error(f"[authz] grant to authz-service failed (PG may be ahead): {exc}")
            if self._shadow is None:
                raise
        record_authz_grant(
            resource_type=resource_type, resource_id=resource_id,
            subject_type=subject_type, subject_id=subject_id,
            role=role, tenant_id=tenant_id,
        )
        self._cache.clear()
        await publish_authz_cache_invalidation()

    async def revoke(
        self,
        resource_type: str,
        resource_id: str,
        subject_type: str,
        subject_id: str,
    ) -> None:
        body = {
            "resource_type": resource_type,
            "resource_id": resource_id,
            "subject_type": subject_type,
            "subject_id": subject_id,
        }
        if self._shadow is not None:
            try:
                await self._shadow.revoke(resource_type, resource_id, subject_type, subject_id)
            except Exception as exc:
                logger.error(f"[authz] shadow revoke from PG failed: {exc}")
        try:
            await self._post("/v1/authz/relationships/delete", body)
        except AuthzUpstreamError as exc:
            logger.error(f"[authz] revoke from authz-service failed: {exc}")
            if self._shadow is None:
                raise
        record_authz_revoke(
            resource_type=resource_type, resource_id=resource_id,
            subject_type=subject_type, subject_id=subject_id,
        )
        self._cache.clear()
        await publish_authz_cache_invalidation()

    async def list_permissions(self, resource_type: str, resource_id: str) -> list[dict]:
        try:
            data = await self._get(
                "/v1/authz/permissions",
                params={"resource_type": resource_type, "resource_id": resource_id},
            )
        except AuthzUpstreamError as exc:
            logger.error(f"[authz] list_permissions fail-close: {exc}")
            return []
        items = list(data or [])
        await self._enrich_created_at(items, resource_type, resource_id)
        return items

    async def _enrich_created_at(
        self, items: list[dict], resource_type: str, resource_id: str
    ) -> None:
        """SpiceDB 关系不存储创建时间; PG resource_permissions 为唯一可信源, 回填 created_at.

        无 shadow 时也直接读 PG (seed / 启动同步数据均落 PG), 保证已授权列表的授权时间非空.
        """
        if not items or all(it.get("created_at") for it in items):
            return
        try:
            pg_adapter = self._shadow
            if pg_adapter is None:
                from agentportcore.engine.infrastructure.postgres.permission_adapter import (
                    _build_postgres_adapter,
                )

                pg_adapter = _build_postgres_adapter()
            pg_rows = await pg_adapter.list_permissions(resource_type, resource_id)
        except Exception as exc:
            logger.debug(f"[authz] list_permissions enrich created_at skipped: {exc}")
            return
        ts_index: dict[tuple, Any] = {}
        for r in pg_rows:
            ts = r.get("created_at")
            if ts is None:
                continue
            ts_index[(r.get("subject_type"), r.get("subject_id"), r.get("role"))] = ts
        for it in items:
            if it.get("created_at"):
                continue
            ts = ts_index.get((it.get("subject_type"), it.get("subject_id"), it.get("role")))
            if ts is not None:
                it["created_at"] = ts

    async def get_user_resource_access(
        self, uid: str, *, resource_type: str, tenant_id: str
    ) -> list[ResourceAccess]:
        try:
            data = await self._get(
                "/v1/authz/user_access",
                params={"uid": uid, "resource_type": resource_type, "tenant_id": tenant_id},
            )
        except AuthzUpstreamError as exc:
            logger.error(f"[authz] get_user_resource_access fail-close: {exc}")
            return []
        return [
            ResourceAccess(resource_type=resource_type, resource_id=r["resource_id"], role=r.get("role", "viewer"))
            for r in (data or [])
        ]

    async def check_system_action(self, uid: str, action: str) -> bool:
        """控制台系统级权限校验 (RBAC 入口层, 7.2)."""
        try:
            data = await self._post("/v1/authz/system_check", {"uid": uid, "action": action})
            return bool(data.get("allow", False))
        except AuthzUpstreamError as exc:
            if self._fail_open:
                logger.warning(f"[authz] check_system_action fail-open degraded (dev, 7.7.6): {exc}")
                return True
            logger.error(f"[authz] check_system_action fail-close: {exc}")
            return False

    # ── 影子验证 (7.16.3) ──────────────────────────────────────
    async def _shadow_compare(self, op: str, body: dict[str, Any], authz_result: Any) -> None:
        try:
            if op == "authorize":
                pg = await self._shadow.authorize(
                    body["resource_type"], body["resource_id"], body["uid"],
                    action=body["action"], tenant_id=body["tenant_id"],
                    group_ids=body["group_ids"],
                )
                if bool(pg) != bool(authz_result):
                    logger.warning(
                        f"[authz-shadow] MISMATCH authorize: body={body} authz={authz_result} pg={pg}"
                    )
            elif op == "filter_readable":
                pg = await self._shadow.filter_readable(
                    body["resource_type"], body["resource_ids"], body["uid"],
                    tenant_id=body["tenant_id"], group_ids=body["group_ids"],
                    action=body["action"],
                )
                if set(pg) != set(authz_result):
                    logger.warning(
                        f"[authz-shadow] MISMATCH filter_readable: body={body} "
                        f"authz={sorted(authz_result)} pg={sorted(pg)}"
                    )
        except Exception as exc:
            logger.warning(f"[authz-shadow] compare error (ignored): {exc}")