from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class McpToolSchema(BaseModel):
    tool_id: str
    description: str
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    tags: list[str] = Field(default_factory=list)


class RateLimitSchema(BaseModel):
    requests_per_minute: int = 60
    burst_multiplier: float = 2.0


class ToolboxCreateRequest(BaseModel):
    toolbox_id: str
    version: str = "1.0.0"
    description: str = ""
    auth_type: Literal["none", "api_key", "oauth2", "jwt", "mutual_tls"] = "none"
    auth_env_var: str | None = None
    rate_limit: RateLimitSchema = Field(default_factory=RateLimitSchema)
    mcp_endpoint: str | None = None
    mcp_transport: str = "streamable_http"
    healthcheck_url: str | None = None
    owner: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    tools: list[McpToolSchema] = Field(default_factory=list)


class ToolboxCreateResponse(BaseModel):
    toolbox_id: str
    version: str
    registered: bool = True


class ToolboxDetailResponse(BaseModel):
    toolbox_id: str
    version: str
    description: str
    auth_type: str
    tool_count: int
    is_remote: bool
    mcp_endpoint: str | None = None
    healthcheck_url: str | None = None
    tools: list[McpToolSchema] = Field(default_factory=list)


class ToolboxListResponse(BaseModel):
    toolboxes: list[dict[str, Any]]


class ToolboxVersionsResponse(BaseModel):
    toolbox_id: str
    versions: list[str]
