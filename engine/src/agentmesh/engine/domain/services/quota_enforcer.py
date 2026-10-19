from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agentmesh.engine.domain.entities.tenant import Tenant
from agentmesh.engine.domain.ports.logger import LoggerPort

if TYPE_CHECKING:
    from agentmesh.engine.domain.ports.tenant_repository import TenantRepositoryPort


class _NullLogger(LoggerPort):
    def debug(self, msg: str, *args, **kwargs) -> None:
        pass

    def info(self, msg: str, *args, **kwargs) -> None:
        pass

    def warning(self, msg: str, *args, **kwargs) -> None:
        pass

    def error(self, msg: str, *args, **kwargs) -> None:
        pass

    def exception(self, msg: str, *args, **kwargs) -> None:
        pass


_logger: LoggerPort = _NullLogger()


def set_logger(logger: LoggerPort) -> None:
    global _logger
    _logger = logger


@dataclass
class TenantResolver:
    """租户解析器：通过注入 TenantRepositoryPort 实现解耦。

    domain 层不直接依赖 infrastructure 的租户仓库实现。
    """

    _repo_provider: Callable[[], TenantRepositoryPort | None] | None = None
    _hash_fn: Callable[[str], str] | None = None

    def set_repository_provider(self, provider: Callable[[], TenantRepositoryPort | None]) -> None:
        self._repo_provider = provider

    def set_hash_function(self, fn: Callable[[str], str]) -> None:
        self._hash_fn = fn

    async def resolve(
        self,
        api_key: str | None = None,
        tenant_id: str | None = None,
    ) -> Tenant:
        repo = self._repo_provider() if self._repo_provider else None

        if api_key:
            hash_fn = self._hash_fn or self._fallback_hash
            key_hash = hash_fn(api_key)
            if repo is not None:
                tenant = await repo.get_by_api_key(key_hash)
                if tenant:
                    return tenant

        if tenant_id:
            if repo is not None:
                tenant = await repo.get_by_id(tenant_id)
                if tenant:
                    return tenant

        if repo is not None:
            default = await repo.get_by_id("default")
            if default:
                return default

        return Tenant(tenant_id="default", name="Default")

    @staticmethod
    def _fallback_hash(api_key: str) -> str:
        import hashlib

        return hashlib.sha256(api_key.encode()).hexdigest()


tenant_resolver = TenantResolver()


async def resolve_tenant(
    api_key: str | None = None,
    tenant_id: str | None = None,
) -> Tenant:
    return await tenant_resolver.resolve(api_key=api_key, tenant_id=tenant_id)


async def check_run_quota(tenant: Tenant) -> str | None:
    allowed, reason = tenant.check_run_allowed()
    if not allowed:
        _logger.warning(f"quota block: {tenant.tenant_id} run denied: {reason}")
    return reason


async def check_llm_quota(tenant: Tenant) -> str | None:
    allowed, reason = tenant.check_llm_call_allowed()
    if not allowed:
        _logger.warning(f"quota block: {tenant.tenant_id} LLM call denied: {reason}")
    return reason


async def check_federation_allowed(tenant: Tenant) -> str | None:
    if not tenant.quota.federation_enabled:
        return f"federation not enabled for tenant {tenant.tenant_id}"
    return None


async def check_p2p_allowed(tenant: Tenant) -> str | None:
    if not tenant.quota.p2p_enabled:
        return f"p2p not enabled for tenant {tenant.tenant_id}"
    return None
