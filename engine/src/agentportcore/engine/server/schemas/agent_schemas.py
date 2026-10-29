from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class AgentInfoResponse(BaseModel):
    id: str
    agent_slug: str = ""
    name: str
    description: str
    capabilities: list[str] = []
    supported_plan_levels: list[str] = Field(default_factory=lambda: ["direct"])
    can_orchestrate: bool = False
    is_subagent_capable: bool = True
    exposes_as_tool: bool = False
    max_subagent_depth: int = 0


class AgentCapability(BaseModel):
    capability: str
    input_schema: dict[str, Any] | None = None
    output_schema: dict[str, Any] | None = None
    cost_per_call: float = 0.0
    avg_latency_ms: int = 0
    success_rate: float = 1.0


class AgentRegistrationRequest(BaseModel):
    agent_id: str
    name: str
    description: str
    capabilities: list[AgentCapability] = []
    enabled: bool = True


class AgentRegistrationResponse(BaseModel):
    agent_id: str
    registered: bool = True


class AgentRegisterRequest(BaseModel):
    agent_id: str
    version: str = "1.0.0"
    slug: str = ""
    name: str = ""
    description: str = ""
    capabilities: list[str] = Field(default_factory=list)
    endpoint: str | None = None
    owner: str = ""
    is_remote: bool = False
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentMatchRequest(BaseModel):
    required_capabilities: list[str]
    top_k: int = Field(default=3, ge=1, le=20)
