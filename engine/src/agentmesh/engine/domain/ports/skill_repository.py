from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass
class SkillRegistrationMeta:
    skill_id: str
    name: str
    description: str = ""
    source: str = "builtin"
    input_schema: dict = field(default_factory=dict)
    output_schema: dict = field(default_factory=dict)
    required_permissions: list[str] = field(default_factory=list)
    risk_level: int = 0
    requires_approval: bool = False


@dataclass
class SkillRecord:
    id: str
    skill_id: str
    name: str
    description: str
    source: str
    risk_level: int
    requires_approval: bool
    is_active: bool = True


@runtime_checkable
class SkillRepositoryPort(Protocol):
    async def register(self, manifest: SkillRegistrationMeta) -> str: ...

    async def get(self, skill_id: str) -> SkillRecord | None: ...

    async def list_all(self, source: str | None = None) -> list[SkillRecord]: ...

    async def unregister(self, skill_id: str) -> bool: ...

    async def toggle_active(self, skill_id: str, is_active: bool) -> SkillRecord | None: ...
