from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class ManifestConfig:
    agent_id: str
    name: str
    uid: str = "platform"
    description: str = ""
    capabilities: list[str] = field(default_factory=list)
    system_prompt: str = ""
    tools: list[str] = field(default_factory=list)
    memory_scope: str = "none"
    risk_level: int = 0
    requires_approval: dict[str, Any] = field(default_factory=dict)
    version: str = "1.0.0"
    config_json: dict[str, Any] = field(default_factory=dict)


@dataclass
class ManifestRecord:
    id: str
    agent_id: str
    uid: str
    name: str
    description: str
    capabilities: list[str]
    system_prompt: str
    tools: list[str]
    memory_scope: str
    risk_level: int
    requires_approval: dict[str, Any]
    version: str
    config_json: dict[str, Any]
    is_active: bool = True


@runtime_checkable
class AgentManifestRepositoryPort(Protocol):
    async def save(self, config: ManifestConfig) -> str: ...

    async def get(self, agent_id: str, uid: str = "platform") -> ManifestRecord | None: ...

    async def list_all(self, uid: str | None = None) -> list[ManifestRecord]: ...
