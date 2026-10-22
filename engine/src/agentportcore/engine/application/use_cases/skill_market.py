from __future__ import annotations

from dataclasses import dataclass, field

from agentportcore.engine.application.deps import logger, skill_repository
from agentportcore.engine.domain.ports.skill_repository import SkillRecord, SkillRegistrationMeta


@dataclass
class SkillRegistrationMetaLocal:
    skill_id: str
    name: str
    description: str = ""
    source: str = "builtin"
    input_schema: dict = field(default_factory=dict)
    output_schema: dict = field(default_factory=dict)
    required_permissions: list[str] = field(default_factory=list)
    risk_level: int = 0
    requires_approval: bool = False

    def to_port(self) -> SkillRegistrationMeta:
        return SkillRegistrationMeta(
            skill_id=self.skill_id,
            name=self.name,
            description=self.description,
            source=self.source,
            input_schema=self.input_schema,
            output_schema=self.output_schema,
            required_permissions=self.required_permissions,
            risk_level=self.risk_level,
            requires_approval=self.requires_approval,
        )


class SkillMarket:
    def __init__(self) -> None:
        self._memory_skills: dict[str, SkillRegistrationMetaLocal] = {}

    async def register(self, manifest: SkillRegistrationMetaLocal) -> str:
        self._memory_skills[manifest.skill_id] = manifest
        skill_id = await skill_repository.register(manifest.to_port())
        logger.info(f"skill registered: {manifest.skill_id} ({skill_id})")
        return skill_id

    async def get(self, skill_id: str) -> SkillRecord | None:
        return await skill_repository.get(skill_id)

    async def list_all(self, source: str | None = None, include_inactive: bool = False) -> list[SkillRecord]:
        return await skill_repository.list_all(source, include_inactive)

    async def unregister(self, skill_id: str) -> bool:
        self._memory_skills.pop(skill_id, None)
        result = await skill_repository.unregister(skill_id)
        if result:
            logger.info(f"skill unregistered: {skill_id}")
        return result

    async def toggle_active(self, skill_id: str, is_active: bool) -> SkillRecord | None:
        record = await skill_repository.toggle_active(skill_id, is_active)
        if record:
            logger.info(f"skill {skill_id} {'enabled' if is_active else 'disabled'}")
        return record


skill_market = SkillMarket()
