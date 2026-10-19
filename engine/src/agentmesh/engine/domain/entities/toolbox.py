from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class AuthType(StrEnum):
    NONE = "none"
    API_KEY = "api_key"
    OAUTH2 = "oauth2"
    JWT = "jwt"
    MUTUAL_TLS = "mutual_tls"


@dataclass
class McpTool:
    tool_id: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    tags: list[str] = field(default_factory=list)


@dataclass
class RateLimit:
    requests_per_minute: int = 60
    burst_multiplier: float = 2.0


@dataclass
class Toolbox:
    toolbox_id: str
    version: str
    description: str = ""
    tools: list[McpTool] = field(default_factory=list)
    auth_type: AuthType = AuthType.NONE
    auth_env_var: str | None = None
    rate_limit: RateLimit = field(default_factory=RateLimit)
    mcp_endpoint: str | None = None
    mcp_transport: str = "streamable_http"
    healthcheck_url: str | None = None
    owner: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def tool_count(self) -> int:
        return len(self.tools)

    @property
    def is_remote(self) -> bool:
        return self.mcp_endpoint is not None and len(self.tools) == 0

    @property
    def is_local(self) -> bool:
        return self.mcp_endpoint is None and len(self.tools) > 0


@dataclass
class ToolboxRegistry:
    _registry: dict[str, dict[str, Toolbox]] = field(default_factory=dict)

    def register(self, toolbox: Toolbox) -> None:
        tb_id = toolbox.toolbox_id
        if tb_id not in self._registry:
            self._registry[tb_id] = {}
        self._registry[tb_id][toolbox.version] = toolbox

    def get(self, toolbox_id: str, version: str | None = None) -> Toolbox | None:
        versions = self._registry.get(toolbox_id)
        if not versions:
            return None
        if version is not None:
            return versions.get(version)
        return self._get_latest(versions)

    def _get_latest(self, versions: dict[str, Toolbox]) -> Toolbox:
        keys = sorted(versions.keys(), key=_semver_tuple, reverse=True)
        return versions[keys[0]]

    def list_all(self) -> list[Toolbox]:
        result: list[Toolbox] = []
        for _tb_id, versions in self._registry.items():
            for ver in sorted(versions.keys(), key=_semver_tuple, reverse=True):
                result.append(versions[ver])
        result.sort(key=lambda tb: (tb.toolbox_id, _semver_tuple(tb.version)))
        return result

    def list_versions(self, toolbox_id: str) -> list[str]:
        versions = self._registry.get(toolbox_id)
        if not versions:
            return []
        return sorted(versions.keys(), key=_semver_tuple, reverse=True)

    def remove(self, toolbox_id: str, version: str | None = None) -> bool:
        versions = self._registry.get(toolbox_id)
        if not versions:
            return False
        if version is None:
            del self._registry[toolbox_id]
            return True
        if version in versions:
            del versions[version]
            if not versions:
                del self._registry[toolbox_id]
            return True
        return False

    @property
    def toolbox_count(self) -> int:
        return len(self._registry)

    @property
    def total_versions(self) -> int:
        return sum(len(v) for v in self._registry.values())


def _semver_tuple(version: str) -> tuple[int, ...]:
    parts = version.split("-")[0].split(".")
    result: list[int] = []
    for p in parts:
        try:
            result.append(int(p))
        except ValueError:
            result.append(0)
    while len(result) < 3:
        result.append(0)
    return tuple(result)


toolbox_registry = ToolboxRegistry()
