from __future__ import annotations

import time
import uuid
from contextvars import ContextVar
from typing import TYPE_CHECKING

from agentportcore.engine.domain.entities.tenant import Tenant
from agentportcore.engine.infrastructure.postgres.tenant_repository import (
    hash_api_key,
    tenant_repository,
)
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import Request
    from starlette.responses import Response

    from agentportcore.engine.infrastructure.postgres.models import AppUser

current_tenant: ContextVar[Tenant] = ContextVar("current_tenant")
current_user: ContextVar["AppUser | None"] = ContextVar("current_user", default=None)


def get_current_user() -> "AppUser | None":
    """读取当前请求认证用户 (由 deps/auth 写入), 供 DB session 注入 RLS 上下文 (7.6.1)."""
    return current_user.get()


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-ID") or request.headers.get("X-Trace-ID") or str(uuid.uuid4())[:24]
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        if "X-Trace-ID" in request.headers:
            response.headers["X-Trace-ID"] = request.headers["X-Trace-ID"]
        return response


import time as _time
from collections import defaultdict as _defaultdict
from threading import Lock as _Lock


class _TokenBucket:
    __slots__ = ('_lock', 'capacity', 'last_refill', 'refill_rate', 'tokens')

    def __init__(self, capacity: int, refill_rate: float):
        self.capacity = capacity
        self.tokens = float(capacity)
        self.refill_rate = refill_rate
        self.last_refill = _time.monotonic()
        self._lock = _Lock()

    def acquire(self, cost: int = 1) -> bool:
        with self._lock:
            now = _time.monotonic()
            elapsed = now - self.last_refill
            self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
            self.last_refill = now
            if self.tokens >= cost:
                self.tokens -= cost
                return True
            return False


class RateLimitMiddleware(BaseHTTPMiddleware):
    SKIP_PATHS = {"/health", "/docs", "/openapi.json", "/open.json"}

    def __init__(self, app, default_rpm: int = 120, redis_url: str = ""):
        super().__init__(app)
        self.default_rpm = default_rpm
        self._buckets: dict[str, _TokenBucket] = {}
        self._buckets_lock = _Lock()
        self._redis_url = redis_url
        self._redis_client = self._init_redis(redis_url)

    @staticmethod
    def _init_redis(url: str):
        if not url:
            return None
        try:
            import redis.asyncio as aioredis
            return aioredis.from_url(url)
        except Exception:
            return None

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.url.path in self.SKIP_PATHS:
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        limit_key = self._resolve_limit_key(request, client_ip)

        allowed = await self._check_allowed(limit_key)
        if not allowed:
            from fastapi.responses import JSONResponse
            body = JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded", "retry_after": 1},
                headers={"Retry-After": "1"},
            )
            body.headers["X-RateLimit-Limit"] = str(self.default_rpm)
            return body

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(self.default_rpm)
        return response

    async def _check_allowed(self, key: str) -> bool:
        if self._redis_client is not None:
            try:
                rkey = f"rl:{key}:{int(_time.time() // 60)}"
                pipe = self._redis_client.pipeline()
                pipe.incr(rkey)
                pipe.expire(rkey, 60)
                count, _ = await pipe.execute()
                return count <= self.default_rpm
            except Exception:
                pass
        bucket = self._get_bucket(key)
        return bucket.acquire()

    @staticmethod
    def _resolve_limit_key(request: "Request", client_ip: str) -> str:
        """7.13: 速率限制维度从 IP 改为 tenant_id + uid (IP 兜底), 与租户配额关联.

        tenant_id 取自 TenantContextMiddleware 注入的 current_tenant ContextVar;
        uid 轻量解码 Bearer token 的 sub; 两者皆无则回退 client_ip.
        """
        tenant_id = ""
        try:
            tenant_id = current_tenant.get().tenant_id or ""
        except Exception:
            pass
        uid = ""
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
            if token.count(".") == 2:
                try:
                    from agentportcore.engine.domain.stable.services.auth_service import (
                        get_auth_service,
                    )

                    payload = get_auth_service().decode_token(token)
                    uid = (payload or {}).get("sub", "") or ""
                except Exception:
                    uid = ""
        if tenant_id or uid:
            return f"t:{tenant_id or '-'}:u:{uid or '-'}"
        return f"ip:{client_ip}"

    def _get_bucket(self, key: str) -> _TokenBucket:
        with self._buckets_lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _TokenBucket(capacity=self.default_rpm, refill_rate=self.default_rpm / 60.0)
                self._buckets[key] = bucket
            return bucket


class TenantContextMiddleware(BaseHTTPMiddleware):
    SKIP_PATHS = {"/health", "/docs", "/openapi.json", "/a2a/.well-known/agent.json"}

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.url.path in self.SKIP_PATHS:
            return await call_next(request)

        tenant = await self._resolve(request)
        token = current_tenant.set(tenant)
        try:
            response = await call_next(request)
            response.headers["X-Tenant-ID"] = tenant.tenant_id
            return response
        finally:
            current_tenant.reset(token)

    async def _resolve(self, request: Request) -> Tenant:
        api_key = request.headers.get("X-API-Key")
        auth_header = request.headers.get("Authorization", "")
        tenant_id = request.headers.get("X-Tenant-ID")

        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
            jwt_tenant = await self._resolve_tenant_from_jwt(token)
            if jwt_tenant:
                return jwt_tenant
            if not api_key:
                api_key = token
        elif any(marker in request.url.path for marker in ("/events", "/stream")):
            # SSE (EventSource) 无法设置 Authorization header, 流式端点从 query 读取 token 解析租户
            qtoken = request.query_params.get("access_token") or request.query_params.get("token")
            if qtoken:
                jwt_tenant = await self._resolve_tenant_from_jwt(qtoken)
                if jwt_tenant:
                    return jwt_tenant

        if api_key:
            key_hash = hash_api_key(api_key)
            tenant = await tenant_repository.get_by_api_key(key_hash)
            if tenant:
                return tenant
        if tenant_id:
            tenant = await tenant_repository.get_by_id(tenant_id)
            if tenant:
                return tenant
        return await tenant_repository.get_by_id("default") or Tenant(tenant_id="default", name="Default")

    @staticmethod
    async def _resolve_tenant_from_jwt(token: str) -> Tenant | None:
        if token.count(".") != 2:
            return None
        try:
            from agentportcore.engine.domain.stable.services.auth_service import get_auth_service

            auth_service = get_auth_service()
            payload = auth_service.decode_token(token)
            if payload is None:
                return None
            tid = payload.get("tenant_id")
            if not tid:
                return None
            tenant = await tenant_repository.get_by_id(tid)
            return tenant
        except Exception:
            return None


def get_current_tenant() -> Tenant:
    return current_tenant.get()