from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ToolDefinition(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any] = Field(default_factory=dict)
    requires_approval: bool = False


class AgentManifest(BaseModel):
    agent_slug: str
    name: str
    description: str = ""
    capabilities: list[str] = Field(default_factory=list)
    system_prompt: str = ""
    tools: list[ToolDefinition] = Field(default_factory=list)
    memory_scope: str = "none"
    risk_level: int = 0
    version: str = "1.0.0"
