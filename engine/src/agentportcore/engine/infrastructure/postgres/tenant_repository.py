from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from agentportcore.engine.domain.entities.tenant import Quota, Tenant, UsageBucket
from agentportcore.engine.domain.ports.tenant_repository import TenantRepositoryPort
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import TenantRecord
from loguru import logger
import secrets

from sqlalchemy import or_, select


def _tenant_from_record(row: TenantRecord) -> Tenant:
    quota_data = row.quota or {}
    usage_data = row.usage or {}
    quota = Quota(**{k: v for k, v in quota_data.items() if k in Quota.__dataclass_fields__})
    usage_defaults = {"last_reset_at": datetime.now(UTC), "last_minute_bucket": 0}
    usage_data = {**usage_defaults, **usage_data}
    usage = UsageBucket(**{k: v for k, v in usage_data.items() if k in UsageBucket.__dataclass_fields__})
    if isinstance(usage.last_reset_at, str):
        usage.last_reset_at = datetime.fromisoformat(usage.last_reset_at.replace("Z", "+00:00"))
    return Tenant(
        tenant_id=row.tenant_id,
        name=row.name,
        plan=row.plan,
        api_key_hash=row.api_key_hash or "",
        quota=quota,
        usage=usage,
        is_active=row.is_active,
        created_at=row.created_at or datetime.now(UTC),
    )


def _tenant_to_record(tenant: Tenant) -> dict:
    return {
        "tenant_id": tenant.tenant_id,
        "name": tenant.name,
        "plan": tenant.plan,
        "api_key_hash": tenant.api_key_hash or None,
        "is_active": tenant.is_active,
        "quota": tenant.quota.__dict__,
        "usage": tenant.usage.__dict__,
    }


class InMemoryTenantRepository(TenantRepositoryPort):
    def __init__(self) -> None:
        self._tenants: dict[str, Tenant] = {}
        self._by_key: dict[str, str] = {}
        self._secondary: dict[str, str] = {}
        self._ensure_default()

    def _ensure_default(self) -> None:
        if "default" not in self._tenants:
            default = Tenant(
                tenant_id="default",
                name="Default Tenant",
                plan="enterprise",
                quota=Quota(
                    max_runs_per_day=100_000,
                    max_concurrent_runs=500,
                    max_tokens_per_day=100_000_000,
                    max_agents=100,
                    federation_enabled=True,
                    p2p_enabled=True,
                ),
            )
            self._tenants["default"] = default

    async def get_by_id(self, tenant_id: str) -> Tenant | None:
        return self._tenants.get(tenant_id)

    async def get_by_api_key(self, api_key_hash: str) -> Tenant | None:
        tid = self._by_key.get(api_key_hash)
        return self._tenants.get(tid) if tid else None

    async def save(self, tenant: Tenant) -> None:
        self._tenants[tenant.tenant_id] = tenant
        if tenant.api_key_hash:
            self._by_key[tenant.api_key_hash] = tenant.tenant_id

    async def increment_usage(
        self,
        tenant_id: str,
        runs: int = 0,
        tokens: int = 0,
        llm_calls: int = 0,
    ) -> None:
        tenant = self._tenants.get(tenant_id)
        if not tenant:
            return
        tenant.usage.reset_daily_if_needed()
        tenant.usage.reset_minute_if_needed()
        tenant.usage.runs_today += runs
        tenant.usage.tokens_today += tokens
        tenant.usage.llm_calls_last_minute += llm_calls

    async def rotate_api_key(self, tenant_id: str) -> str:
        new_key = secrets.token_urlsafe(32)
        new_hash = hash_api_key(new_key)
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            raise KeyError(f"tenant {tenant_id} not found")
        old_secondary = self._secondary.get(tenant_id)
        if old_secondary:
            self._by_key.pop(old_secondary, None)
        self._secondary[tenant_id] = new_hash
        self._by_key[new_hash] = tenant_id
        return new_key

    async def promote_api_key(self, tenant_id: str) -> None:
        tenant = self._tenants.get(tenant_id)
        secondary = self._secondary.pop(tenant_id, None)
        if tenant is None or not secondary:
            return
        old_primary = tenant.api_key_hash
        if old_primary:
            self._by_key.pop(old_primary, None)
        tenant.api_key_hash = secondary
        self._by_key[secondary] = tenant_id


class PostgresTenantRepository(TenantRepositoryPort):
    async def get_by_id(self, tenant_id: str) -> Tenant | None:
        async with db_manager.read_session() as session:
            row = await session.execute(select(TenantRecord).where(TenantRecord.tenant_id == tenant_id))
            record = row.scalar_one_or_none()
            if record is None:
                return None
            return _tenant_from_record(record)

    async def get_by_api_key(self, api_key_hash: str) -> Tenant | None:
        async with db_manager.read_session() as session:
            row = await session.execute(
                select(TenantRecord).where(
                    or_(
                        TenantRecord.api_key_hash == api_key_hash,
                        TenantRecord.api_key_hash_secondary == api_key_hash,
                    )
                )
            )
            record = row.scalar_one_or_none()
            if record is None:
                return None
            return _tenant_from_record(record)

    async def rotate_api_key(self, tenant_id: str) -> str:
        new_key = secrets.token_urlsafe(32)
        new_hash = hash_api_key(new_key)
        async with db_manager.session() as session:
            row = await session.execute(select(TenantRecord).where(TenantRecord.tenant_id == tenant_id))
            record = row.scalar_one_or_none()
            if record is None:
                raise KeyError(f"tenant {tenant_id} not found")
            record.api_key_hash_secondary = new_hash
        return new_key

    async def promote_api_key(self, tenant_id: str) -> None:
        async with db_manager.session() as session:
            row = await session.execute(select(TenantRecord).where(TenantRecord.tenant_id == tenant_id))
            record = row.scalar_one_or_none()
            if record is None or not record.api_key_hash_secondary:
                return
            record.api_key_hash = record.api_key_hash_secondary
            record.api_key_hash_secondary = None

    async def save(self, tenant: Tenant) -> None:
        data = _tenant_to_record(tenant)
        async with db_manager.session() as session:
            existing = await session.execute(select(TenantRecord).where(TenantRecord.tenant_id == tenant.tenant_id))
            record = existing.scalar_one_or_none()
            if record:
                for k, v in data.items():
                    setattr(record, k, v)
            else:
                record = TenantRecord(**data)
                session.add(record)

    async def increment_usage(
        self,
        tenant_id: str,
        runs: int = 0,
        tokens: int = 0,
        llm_calls: int = 0,
    ) -> None:
        async with db_manager.session() as session:
            row = await session.execute(select(TenantRecord).where(TenantRecord.tenant_id == tenant_id))
            record = row.scalar_one_or_none()
            if record is None:
                return
            tenant = _tenant_from_record(record)
            tenant.usage.reset_daily_if_needed()
            tenant.usage.reset_minute_if_needed()
            tenant.usage.runs_today += runs
            tenant.usage.tokens_today += tokens
            tenant.usage.llm_calls_last_minute += llm_calls
            record.usage = tenant.usage.__dict__


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _create_default_instance() -> TenantRepositoryPort:
    from agentportcore.engine.infrastructure.postgres.database import DatabaseManager

    if DatabaseManager.is_available():
        logger.info("Using PostgresTenantRepository (database available)")
        return PostgresTenantRepository()
    logger.warning("Database not available, falling back to InMemoryTenantRepository")
    return InMemoryTenantRepository()


tenant_repository: TenantRepositoryPort = _create_default_instance()
