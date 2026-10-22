from __future__ import annotations

from pathlib import Path

from agentportcore.engine.domain.entities.agent import AgentManifest, ToolManifest
from agentportcore.engine.domain.ports.logger import LoggerPort
from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability


class _NullLogger(LoggerPort):
    def debug(self, msg: str, *args, **kwargs) -> None:
        pass

    def info(self, msg: str, *args, **kwargs) -> None:
        pass

    def warning(self, msg: str, *args, **kwargs) -> None:
        pass

    def error(self, msg: str, *args, **kwargs) -> None:
        pass

    def exception(self, msg: str, *args, **kwargs) -> None:
        pass


_logger: LoggerPort = _NullLogger()


def set_logger(logger: LoggerPort) -> None:
    global _logger
    _logger = logger


def load_agent_manifest_yaml(yaml_path: str | Path) -> AgentManifest:
    import yaml

    path = Path(yaml_path)
    with open(path) as f:
        data = yaml.safe_load(f)

    if not isinstance(data, dict):
        raise ValueError(f"Invalid YAML format in {path}")

    raw_caps = data.get("capabilities", [])
    capabilities = [AgentCapability.from_string(c) if isinstance(c, str) else c for c in raw_caps]

    raw_tools = data.get("tools", [])
    if not raw_tools and data.get("required_tools"):
        raw_tools = [{"name": t} if isinstance(t, str) else t for t in data["required_tools"]]
    tools: list[ToolManifest] = []
    for t in raw_tools:
        if isinstance(t, dict):
            tools.append(
                ToolManifest(
                    name=t.get("name", ""),
                    description=t.get("description", ""),
                    input_schema=t.get("input_schema", {}),
                    output_schema=t.get("output_schema", {}),
                    side_effect=t.get("side_effect", "read_only"),
                )
            )
        elif isinstance(t, str):
            tools.append(ToolManifest(name=t))

    agent_id = data.get("agent_id") or data.get("slug") or path.stem
    version = data.get("version", "0.1.0")
    if data.get("model_profile") and not data.get("input_schema"):
        data["input_schema"] = data["model_profile"]

    return AgentManifest(
        slug=agent_id,
        name=data.get("name", agent_id),
        version=version,
        author=data.get("author", ""),
        description=data.get("description", ""),
        capabilities=capabilities,
        input_schema=data.get("input_schema", {}),
        output_schema=data.get("output_schema", {}),
        tools=tools,
        knowledge_bases=data.get("knowledge_bases", []),
        mcp_servers=data.get("mcp_servers", []),
        tags=data.get("tags", []),
        is_active=data.get("is_active", True),
    )


def load_all_agent_manifests(manifests_dir: str | Path) -> list[AgentManifest]:
    path = Path(manifests_dir)
    if not path.exists():
        _logger.debug(f"Agent manifests dir not found: {path}")
        return []

    manifests: list[AgentManifest] = []
    for yaml_file in sorted(path.glob("*.yaml")) + sorted(path.glob("*.yml")):
        try:
            manifest = load_agent_manifest_yaml(yaml_file)
            manifests.append(manifest)
            _logger.info(f"Loaded agent manifest: {manifest.slug} from {yaml_file}")
        except Exception as exc:
            _logger.warning(f"Failed to load agent manifest {yaml_file}: {exc}")

    return manifests
