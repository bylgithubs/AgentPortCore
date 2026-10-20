from __future__ import annotations

import time
import uuid
from contextvars import ContextVar
from typing import TYPE_CHECKING

from agenthexcore.engine.domain.entities.tenant import Tenant
from agenthexcore.engine.infrastructure.postgres.tenant_repository import (
    hash_api_key,
    tenant_repository,
)
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import Request
    from starlette.responses import Response

current_tenant: ContextVar[Tenant] = ContextVar("current_tenant")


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
        api_key = request.headers.get("X-API-Key") or request.headers.get("Authorization", "").replace("Bearer ", "")
        tenant_id = request.headers.get("X-Tenant-ID")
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


def get_current_tenant() -> Tenant:
    return current_tenant.get()
