from __future__ import annotations

from agentportcore.engine.domain.ports.skill_repository import SkillRecord, SkillRegistrationMeta, SkillRepositoryPort


class PostgresSkillRepository(SkillRepositoryPort):
    async def register(self, manifest: SkillRegistrationMeta) -> str:
        import uuid

        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentSkill

        skill_id = uuid.uuid4().hex
        async with db_manager.session() as db:
            skill = AgentSkill(
                id=skill_id,
                skill_id=manifest.skill_id,
                name=manifest.name,
                description=manifest.description,
                source=manifest.source,
                risk_level=manifest.risk_level,
                requires_approval=manifest.requires_approval,
                is_active=True,
            )
            db.add(skill)
        return skill_id

    async def get(self, skill_id: str) -> SkillRecord | None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentSkill
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            result = await db.execute(
                select(AgentSkill).where(AgentSkill.skill_id == skill_id, AgentSkill.is_active.is_(True))
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            return SkillRecord(
                id=row.id,
                skill_id=row.skill_id,
                name=row.name,
                description=row.description,
                source=row.source,
                risk_level=row.risk_level,
                requires_approval=row.requires_approval,
                is_active=row.is_active,
            )

    async def list_all(self, source: str | None = None, include_inactive: bool = False) -> list[SkillRecord]:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentSkill
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            stmt = select(AgentSkill)
            if not include_inactive:
                stmt = stmt.where(AgentSkill.is_active.is_(True))
            if source:
                stmt = stmt.where(AgentSkill.source == source)
            result = await db.execute(stmt)
            records: list[SkillRecord] = []
            for row in result.scalars().all():
                records.append(
                    SkillRecord(
                        id=row.id,
                        skill_id=row.skill_id,
                        name=row.name,
                        description=row.description,
                        source=row.source,
                        risk_level=row.risk_level,
                        requires_approval=row.requires_approval,
                        is_active=row.is_active,
                    )
                )
            return records

    async def unregister(self, skill_id: str) -> bool:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentSkill
        from sqlalchemy import select

        async with db_manager.session() as db:
            result = await db.execute(select(AgentSkill).where(AgentSkill.skill_id == skill_id))
            skill = result.scalar_one_or_none()
            if skill is None:
                return False
            skill.is_active = False
            return True

    async def toggle_active(self, skill_id: str, is_active: bool) -> SkillRecord | None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentSkill
        from sqlalchemy import select

        async with db_manager.session() as db:
            result = await db.execute(select(AgentSkill).where(AgentSkill.skill_id == skill_id))
            skill = result.scalar_one_or_none()
            if skill is None:
                return None
            skill.is_active = is_active
            return SkillRecord(
                id=skill.id,
                skill_id=skill.skill_id,
                name=skill.name,
                description=skill.description,
                source=skill.source,
                risk_level=skill.risk_level,
                requires_approval=skill.requires_approval,
                is_active=skill.is_active,
            )
