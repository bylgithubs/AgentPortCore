from __future__ import annotations

from agentportcore.engine.agents.skills.base import SkillManifest, SkillRegistry


def test_skill_registry_register_and_get():
    SkillRegistry._instance = None
    registry = SkillRegistry()
    manifest = SkillManifest(
        skill_id="test-skill",
        name="Test Skill",
        version="1.0.0",
        description="A test skill",
        capabilities=["test", "demo"],
    )
    from agentportcore.engine.agents.skills.base import SkillRegistration

    registry.register(SkillRegistration(manifest=manifest))

    retrieved = registry.get("test-skill")
    assert retrieved is not None
    assert retrieved.manifest.capabilities == ["test", "demo"]

    by_caps = registry.list_by_capability("test")
    assert len(by_caps) >= 1

    SkillRegistry._instance = None
