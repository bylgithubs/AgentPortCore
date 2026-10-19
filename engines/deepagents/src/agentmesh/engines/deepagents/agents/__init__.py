from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path
from typing import Any


_discovered_agents: dict[str, dict[str, Any]] | None = None


def _discover_agents() -> dict[str, dict[str, Any]]:
    global _discovered_agents
    if _discovered_agents is not None:
        return _discovered_agents

    agents_root = Path(__file__).parent
    src_root = agents_root.parent.parent.parent.parent
    registry: dict[str, dict[str, Any]] = {}

    for manifest_path in agents_root.rglob("manifest.py"):
        try:
            rel = manifest_path.relative_to(src_root)
            mod_path = str(rel).replace("/", ".").replace("\\", ".").removesuffix(".py")
            mod = importlib.import_module(mod_path)
            builtin: dict[str, dict[str, Any]] | None = getattr(mod, "BUILTIN_AGENTS", None)
            if builtin:
                registry.update(builtin)
        except Exception as e:
            continue

    _discovered_agents = registry
    return registry


def get_agent_manifest(agent_slug: str) -> dict[str, Any] | None:
    return _discover_agents().get(agent_slug)


def list_agent_slugs() -> list[str]:
    return sorted(_discover_agents().keys())


def reload_agents() -> dict[str, dict[str, Any]]:
    import sys
    global _discovered_agents
    for mod_name in list(sys.modules):
        if "deepagents.agents" in mod_name and mod_name.endswith("manifest"):
            del sys.modules[mod_name]
    _discovered_agents = None
    return _discover_agents()