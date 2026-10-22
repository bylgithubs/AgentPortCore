from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class RegisteredTool(BaseModel):
    tool_id: str
    source: Literal["local", "mcp_remote", "builtin"] = "builtin"
    mcp_endpoint: str | None = None
    tool_schema: dict[str, Any] = Field(default_factory=dict, alias="schema")
    requires_auth: bool = False
    capabilities: list[str] = []

    model_config = {"populate_by_name": True}


class ToolsListResponse(BaseModel):
    tools: list[RegisteredTool]


class ToolRegisterRequest(BaseModel):
    tool_id: str
    source: Literal["local", "mcp_remote", "builtin"] = "builtin"
    mcp_endpoint: str | None = None
    tool_schema: dict[str, Any] = Field(default_factory=dict, alias="schema")
    requires_auth: bool = False
    capabilities: list[str] = []

    model_config = {"populate_by_name": True}


class ToolRegisterResponse(BaseModel):
    tool_id: str
    registered: bool = True
