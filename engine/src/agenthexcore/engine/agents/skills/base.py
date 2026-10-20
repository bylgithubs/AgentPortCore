from __future__ import annotations

import importlib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass
class SkillManifest:
    skill_id: str
    name: str
    version: str
    description: str
    capabilities: list[str] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    install_mode: str = "local"
    entry_point: str = ""
    requires_approval: list[str] = field(default_factory=list)


@dataclass
class SkillRegistration:
    manifest: SkillManifest
    handler: Callable | None = None
    installed: bool = False
    health_check_url: str | None = None


class SkillRegistry:
    _instance: SkillRegistry | None = None

    def __new__(cls) -> SkillRegistry:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._skills: dict[str, SkillRegistration] = {}

    def register(self, registration: SkillRegistration) -> None:
        self._skills[registration.manifest.skill_id] = registration

    def get(self, skill_id: str) -> SkillRegistration | None:
        return self._skills.get(skill_id)

    def list_by_capability(self, capability: str) -> list[SkillRegistration]:
        return [s for s in self._skills.values() if capability in s.manifest.capabilities]

    def list_all(self) -> list[SkillManifest]:
        return [s.manifest for s in self._skills.values()]

    def get_all_registrations(self) -> list[SkillRegistration]:
        return list(self._skills.values())

    def unregister(self, skill_id: str) -> bool:
        if skill_id in self._skills:
            del self._skills[skill_id]
            return True
        return False


skill_registry = SkillRegistry()


def load_manifest_from_yaml(content: str) -> SkillManifest:
    try:
        import yaml
    except ImportError:
        raise ImportError("pyyaml required to load Skill manifests: pip install pyyaml")
    data = yaml.safe_load(content) or {}
    return SkillManifest(
        skill_id=data.get("skill_id", data.get("id", "")),
        name=data.get("name", ""),
        version=data.get("version", "0.1.0"),
        description=data.get("description", ""),
        capabilities=data.get("capabilities", []),
        tools=data.get("tools", []),
        dependencies=data.get("dependencies", []),
        install_mode=data.get("install_mode", "local"),
        entry_point=data.get("entry_point", ""),
        requires_approval=data.get("requires_approval", []),
    )


def discover_skills_in_directory(skill_dir: str) -> list[SkillRegistration]:
    discovered: list[SkillRegistration] = []
    base = Path(skill_dir)
    if not base.exists():
        return discovered
    for manifest_file in base.rglob("skill.yaml"):
        try:
            manifest = load_manifest_from_yaml(manifest_file.read_text())
            reg = SkillRegistration(manifest=manifest, installed=True)
            if manifest.entry_point:
                try:
                    module_path, func_name = manifest.entry_point.rsplit(":", 1)
                    module = importlib.import_module(module_path)
                    reg.handler = getattr(module, func_name)
                except Exception:
                    reg.installed = False
            discovered.append(reg)
        except Exception:
            pass
    return discovered


def generate_skill_id() -> str:
    return uuid.uuid4().hex[:12]
