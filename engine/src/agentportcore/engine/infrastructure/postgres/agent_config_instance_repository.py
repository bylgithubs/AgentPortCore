from __future__ import annotations

import json
import logging
from typing import Any

from agentportcore.engine.domain.entities.agent import AgentConfigInstance
from agentportcore.engine.domain.ports.agent_config_instance import AgentConfigVersionConflictError


class PostgresAgentConfigInstanceRepo:
    """AgentConfigInstance 的 PostgreSQL 持久化适配器.

    依赖: infrastructure/postgres/models.py 中的 AgentConfigInstance 模型 + Alembic migration.
    若 DB 不可用 (如测试环境), 自动降级到内存实现.
    """

    _fallback = None

    def __init__(self, logger: logging.Logger | None = None, auto_fallback: bool = True) -> None:
        self._logger = logger or logging.getLogger(__name__)
        self._auto_fallback = auto_fallback
        from agentportcore.engine.infrastructure.postgres.database import DatabaseManager

        self._db_available = DatabaseManager.is_available()
        if not self._db_available and auto_fallback:
            from agentportcore.engine.infrastructure.repo.in_memory_agent_config_instance_repo import (
                InMemoryAgentConfigInstanceRepo,
            )

            PostgresAgentConfigInstanceRepo._fallback = InMemoryAgentConfigInstanceRepo(logger)
            self._logger.warning("Database not available for AgentConfigInstance, falling back to InMemory")

    def _row_to_instance(self, row: Any) -> AgentConfigInstance:
        config_overrides = json.loads(row.config_overrides_json or "{}") if isinstance(
            row.config_overrides_json, str
        ) else row.config_overrides_json or {}
        return AgentConfigInstance(
            manifest_slug=row.manifest_slug,
            tenant_id=row.tenant_id,
            owner_user_id=row.owner_user_id,
            instance_id=row.id,
            config_overrides=config_overrides,
            is_subagent=bool(row.is_subagent),
            referenced_subagents=list(row.referenced_subagents or []),
            version=row.version or "1.0.0",
            description=row.description or "",
            is_default=bool(row.is_default),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def create(
        self,
        *,
        manifest_slug: str,
        tenant_id: str,
        owner_user_id: str,
        config_overrides: dict[str, Any],
        is_subagent: bool = False,
        referenced_subagents: list[str] | None = None,
    ) -> AgentConfigInstance:
        if not self._db_available and self._auto_fallback:
            return self._fallback.create(
                manifest_slug=manifest_slug,
                tenant_id=tenant_id,
                owner_user_id=owner_user_id,
                config_overrides=config_overrides,
                is_subagent=is_subagent,
                referenced_subagents=referenced_subagents,
            )

        import uuid

        from agentportcore.engine.infrastructure.postgres.database import db_manager, utc_now
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel
        from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

        inst_id = uuid.uuid4()
        async with db_manager.session() as db:
            row = DBModel(
                id=str(inst_id),
                manifest_slug=manifest_slug,
                tenant_id=tenant_id,
                owner_user_id=owner_user_id,
                config_overrides_json=json.dumps(config_overrides or {}, ensure_ascii=False),
                is_subagent=is_subagent,
                referenced_subagents=list(referenced_subagents or []),
                version="1.0.0",
                is_default=False,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.add(row)

        await get_permission_adapter().grant(
            resource_type="agent_instance",
            resource_id=str(inst_id),
            subject_type="user",
            subject_id=owner_user_id,
            role="owner",
            tenant_id=tenant_id,
        )

        return AgentConfigInstance(
            manifest_slug=manifest_slug,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            instance_id=inst_id,
            config_overrides=config_overrides or {},
            is_subagent=is_subagent,
            referenced_subagents=list(referenced_subagents or []),
        )

    async def count_by_tenant(self, tenant_id: str) -> int:
        if not self._db_available and self._auto_fallback:
            return await self._fallback.count_by_tenant(tenant_id)

        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel
        from sqlalchemy import func, select

        async with db_manager.session() as db:
            result = await db.execute(
                select(func.count()).select_from(DBModel).where(DBModel.tenant_id == tenant_id)
            )
            return result.scalar() or 0

    async def get(self, instance_id: str) -> AgentConfigInstance | None:
        _iid = str(instance_id)
        if not self._db_available and self._auto_fallback:
            return self._fallback.get(_iid)
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            result = await db.execute(select(DBModel).where(DBModel.id == _iid))
            row = result.scalar_one_or_none()
            return self._row_to_instance(row) if row else None

    async def get_by_owner(self, owner_user_id: str) -> list[AgentConfigInstance]:
        if not self._db_available and self._auto_fallback:
            return self._fallback.get_by_owner(owner_user_id)
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            result = await db.execute(
                select(DBModel).where(DBModel.owner_user_id == owner_user_id)
            )
            return [self._row_to_instance(r) for r in result.scalars().all()]

    async def list_visible(
        self,
        tenant_id: str,
        user_id: str,
        group_ids: list[str] | None = None,
    ) -> list[AgentConfigInstance]:
        if not self._db_available and self._auto_fallback:
            return self._fallback.list_visible(tenant_id, user_id, group_ids)
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            result = await db.execute(
                select(DBModel).where(DBModel.tenant_id == tenant_id)
            )
            rows = list(result.scalars().all())
            instances = [self._row_to_instance(r) for r in rows]

        from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

        adapter = get_permission_adapter()
        visible: list[AgentConfigInstance] = []
        for inst in instances:
            if await adapter.authorize(
                "agent_instance",
                str(inst.instance_id),
                user_id,
                action="read",
                tenant_id=tenant_id,
                group_ids=group_ids,
            ):
                visible.append(inst)
        return visible

    async def update_config(
        self,
        instance_id: str,
        config_overrides: dict[str, Any] | None = None,
        expected_version: str | None = None,
    ) -> AgentConfigInstance:
        _iid = str(instance_id)
        if not self._db_available and self._auto_fallback:
            return self._fallback.update_config(_iid, config_overrides, expected_version)
        from agentportcore.engine.infrastructure.postgres.database import db_manager, utc_now
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel

        async with db_manager.session() as db:
            row = await db.get(DBModel, _iid)
            if row is None:
                raise KeyError(f"AgentConfigInstance {instance_id} not found")
            if expected_version is not None and row.version != expected_version:
                raise AgentConfigVersionConflictError(
                    f"AgentConfigInstance {instance_id}: expected version {expected_version}, "
                    f"actual {row.version}"
                )
            if config_overrides is not None:
                existing = json.loads(row.config_overrides_json or "{}")
                existing.update(config_overrides)
                row.config_overrides_json = json.dumps(existing, ensure_ascii=False)
            row.updated_at = utc_now()
        fetched = await self.get(_iid)
        if fetched is None:
            raise KeyError(f"AgentConfigInstance {instance_id} vanished after update")
        fetched.bump_version()
        return fetched

    async def delete(self, instance_id: str) -> bool:
        _iid = str(instance_id)
        if not self._db_available and self._auto_fallback:
            return self._fallback.delete(_iid)
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel

        async with db_manager.session() as db:
            row = await db.get(DBModel, _iid)
            if row is None:
                return False
            await db.delete(row)
            return True

    async def set_default(self, tenant_id: str, instance_id: str | None) -> None:
        _iid = str(instance_id) if instance_id is not None else None
        if not self._db_available and self._auto_fallback:
            return self._fallback.set_default(tenant_id, _iid)
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel

        async with db_manager.session() as db:
            rows = await db.execute(
                __import__("sqlalchemy").select(DBModel).where(DBModel.tenant_id == tenant_id)
            )
            for r in rows.scalars().all():
                r.is_default = (_iid is not None and r.id == _iid)

    async def find_by_manifest(self, manifest_slug: str) -> list[AgentConfigInstance]:
        if not self._db_available and self._auto_fallback:
            return self._fallback.find_by_manifest(manifest_slug)
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentConfigInstance as DBModel
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            result = await db.execute(
                select(DBModel).where(DBModel.manifest_slug == manifest_slug)
            )
            return [self._row_to_instance(r) for r in result.scalars().all()]
