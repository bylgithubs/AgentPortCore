from __future__ import annotations

from agentportcore.engine.domain.ports.manifest_repository import (
    AgentManifestRepositoryPort,
    ManifestConfig,
    ManifestRecord,
)


class PostgresAgentManifestRepository(AgentManifestRepositoryPort):
    async def save(self, config: ManifestConfig) -> str:
        import uuid

        from agentportcore.engine.infrastructure.postgres.database import db_manager, utc_now
        from agentportcore.engine.infrastructure.postgres.models import AgentManifest
        from sqlalchemy import select

        manifest_id = uuid.uuid4().hex
        async with db_manager.session() as db:
            existing = await db.execute(
                select(AgentManifest).where(
                    AgentManifest.agent_id == config.agent_id,
                    AgentManifest.uid == config.uid,
                )
            )
            current = existing.scalar_one_or_none()
            if current:
                current.name = config.name
                current.description = config.description
                current.capabilities = config.capabilities
                current.system_prompt = config.system_prompt
                current.tools = config.tools
                current.memory_scope = config.memory_scope
                current.risk_level = config.risk_level
                current.requires_approval = config.requires_approval
                current.version = config.version
                current.config_json = config.config_json
                current.updated_at = utc_now()
            else:
                manifest = AgentManifest(
                    id=manifest_id,
                    agent_id=config.agent_id,
                    uid=config.uid,
                    name=config.name,
                    description=config.description,
                    capabilities=config.capabilities,
                    system_prompt=config.system_prompt,
                    tools=config.tools,
                    memory_scope=config.memory_scope,
                    risk_level=config.risk_level,
                    requires_approval=config.requires_approval,
                    version=config.version,
                    config_json=config.config_json,
                    is_active=True,
                )
                db.add(manifest)
        return manifest_id

    async def get(self, agent_id: str, uid: str = "platform") -> ManifestRecord | None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentManifest
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            result = await db.execute(
                select(AgentManifest).where(
                    AgentManifest.agent_id == agent_id,
                    AgentManifest.uid == uid,
                    AgentManifest.is_active.is_(True),
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            return ManifestRecord(
                id=row.id,
                agent_id=row.agent_id,
                uid=row.uid,
                name=row.name,
                description=row.description,
                capabilities=row.capabilities,
                system_prompt=row.system_prompt,
                tools=row.tools,
                memory_scope=row.memory_scope,
                risk_level=row.risk_level,
                requires_approval=row.requires_approval,
                version=row.version,
                config_json=row.config_json,
                is_active=row.is_active,
            )

    async def list_all(self, uid: str | None = None) -> list[ManifestRecord]:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentManifest
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            stmt = select(AgentManifest).where(AgentManifest.is_active.is_(True))
            if uid:
                stmt = stmt.where(AgentManifest.uid == uid)
            result = await db.execute(stmt)
            records: list[ManifestRecord] = []
            for row in result.scalars().all():
                records.append(
                    ManifestRecord(
                        id=row.id,
                        agent_id=row.agent_id,
                        uid=row.uid,
                        name=row.name,
                        description=row.description,
                        capabilities=row.capabilities,
                        system_prompt=row.system_prompt,
                        tools=row.tools,
                        memory_scope=row.memory_scope,
                        risk_level=row.risk_level,
                        requires_approval=row.requires_approval,
                        version=row.version,
                        config_json=row.config_json,
                        is_active=row.is_active,
                    )
                )
            return records
