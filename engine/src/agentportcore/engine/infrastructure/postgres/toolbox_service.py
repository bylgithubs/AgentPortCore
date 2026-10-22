from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.entities.toolbox import AuthType, McpTool, RateLimit, Toolbox, ToolboxRegistry


def toolbox_to_dict(tb: Toolbox) -> dict[str, Any]:
    return {
        "toolbox_id": tb.toolbox_id,
        "version": tb.version,
        "description": tb.description,
        "auth_type": tb.auth_type.value,
        "auth_env_var": tb.auth_env_var,
        "rate_limit": {
            "requests_per_minute": tb.rate_limit.requests_per_minute,
            "burst_multiplier": tb.rate_limit.burst_multiplier,
        },
        "mcp_endpoint": tb.mcp_endpoint,
        "mcp_transport": tb.mcp_transport,
        "healthcheck_url": tb.healthcheck_url,
        "owner": tb.owner,
        "metadata": tb.metadata,
        "tools": [
            {
                "tool_id": t.tool_id,
                "description": t.description,
                "input_schema": t.input_schema,
                "output_schema": t.output_schema,
                "tags": t.tags,
            }
            for t in tb.tools
        ],
    }


def dict_to_toolbox(data: dict[str, Any]) -> Toolbox:
    tools = [
        McpTool(
            tool_id=t["tool_id"],
            description=t.get("description", ""),
            input_schema=t.get("input_schema", {}),
            output_schema=t.get("output_schema"),
            tags=t.get("tags", []),
        )
        for t in data.get("tools", [])
    ]
    rl = data.get("rate_limit", {})
    return Toolbox(
        toolbox_id=data["toolbox_id"],
        version=data.get("version", "1.0.0"),
        description=data.get("description", ""),
        tools=tools,
        auth_type=AuthType(data.get("auth_type", "none")),
        auth_env_var=data.get("auth_env_var"),
        rate_limit=RateLimit(
            requests_per_minute=rl.get("requests_per_minute", 60),
            burst_multiplier=rl.get("burst_multiplier", 2.0),
        ),
        mcp_endpoint=data.get("mcp_endpoint"),
        mcp_transport=data.get("mcp_transport", "streamable_http"),
        healthcheck_url=data.get("healthcheck_url"),
        owner=data.get("owner"),
        metadata=data.get("metadata", {}),
    )


class ToolboxService:
    def __init__(self, registry: ToolboxRegistry | None = None) -> None:
        self.registry = registry or ToolboxRegistry()

    def register(self, toolbox: Toolbox) -> None:
        self.registry.register(toolbox)

    def get(self, toolbox_id: str, version: str | None = None) -> Toolbox | None:
        return self.registry.get(toolbox_id, version)

    def list_all(self) -> list[Toolbox]:
        return self.registry.list_all()

    def list_versions(self, toolbox_id: str) -> list[str]:
        return self.registry.list_versions(toolbox_id)

    def remove(self, toolbox_id: str, version: str | None = None) -> bool:
        return self.registry.remove(toolbox_id, version)

    def register_from_dict(self, data: dict[str, Any]) -> Toolbox:
        tb = dict_to_toolbox(data)
        self.registry.register(tb)
        return tb

    def get_as_dict(self, toolbox_id: str, version: str | None = None) -> dict[str, Any] | None:
        tb = self.registry.get(toolbox_id, version)
        return toolbox_to_dict(tb) if tb else None
