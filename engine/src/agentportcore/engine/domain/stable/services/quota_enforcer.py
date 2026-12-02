from __future__ import annotations

from dataclasses import dataclass

from agentportcore.engine.domain.entities.tenant import Tenant
from agentportcore.engine.domain.ports.logger import LoggerPort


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


class QuotaExceededError(Exception):
    """7.13: 租户配额超限, fail-close 拒绝操作 (max_agents / max_storage_mb 等)."""


def check_max_agents(tenant: Tenant, current_count: int) -> str | None:
    """7.13: 校验租户 max_agents 配额. 返回 None 表示通过, 否则返回拒绝原因."""
    limit = tenant.quota.max_agents
    if limit and current_count >= limit:
        reason = f"tenant {tenant.tenant_id} agent quota exceeded: {current_count}/{limit}"
        _logger.warning(f"quota block: {reason}")
        return reason
    return None


def check_max_storage_mb(tenant: Tenant, current_bytes: int) -> str | None:
    """7.13: 校验租户 max_storage_mb 配额. current_bytes 单位字节."""
    limit_mb = tenant.quota.max_storage_mb
    if limit_mb and current_bytes > limit_mb * 1024 * 1024:
        reason = (
            f"tenant {tenant.tenant_id} storage quota exceeded: "
            f"{current_bytes / 1024 / 1024:.1f}MB/{limit_mb}MB"
        )
        _logger.warning(f"quota block: {reason}")
        return reason
    return None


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
