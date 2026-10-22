from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

import yaml
from agentportcore.engine.application.deps import logger, manifest_repository
from agentportcore.engine.domain.ports.manifest_repository import ManifestConfig, ManifestRecord


@dataclass
class AgentManifestConfig:
    agent_id: str
    name: str
    description: str = ""
    capabilities: list[str] = field(default_factory=list)
    system_prompt: str = ""
    tools: list[str] = field(default_factory=list)
    memory_scope: str = "none"
    risk_level: int = 0
    requires_approval: dict[str, Any] = field(default_factory=dict)
    version: str = "1.0.0"
    config_json: dict[str, Any] = field(default_factory=dict)
    uid: str = "platform"

    @classmethod
    def from_yaml_text(cls, yaml_text: str) -> AgentManifestConfig:
        data = yaml.safe_load(yaml_text) if yaml_text.strip().startswith("version:") else {}
        if not data:
            data = yaml.safe_load(yaml_text) or {}
        return cls(
            agent_id=data.get("agent_id", ""),
            name=data.get("name", data.get("agent_id", "")),
            description=data.get("description", ""),
            capabilities=data.get("capabilities", []),
            system_prompt=data.get("system_prompt", ""),
            tools=data.get("tools", []),
            memory_scope=data.get("memory_scope", "none"),
            risk_level=data.get("risk_level", 0),
            requires_approval=data.get("requires_approval", {}),
            version=data.get("version", "1.0.0"),
            config_json=data.get("config", {}),
        )

    @classmethod
    def from_dict(cls, data: dict) -> AgentManifestConfig:
        return cls(
            agent_id=data.get("agent_id", ""),
            name=data.get("name", data.get("agent_id", "")),
            description=data.get("description", ""),
            capabilities=data.get("capabilities", []),
            system_prompt=data.get("system_prompt", ""),
            tools=data.get("tools", []),
            memory_scope=data.get("memory_scope", "none"),
            risk_level=data.get("risk_level", 0),
            requires_approval=data.get("requires_approval", {}),
            version=data.get("version", "1.0.0"),
            config_json=data.get("config", {}),
            uid=data.get("uid", "platform"),
        )

    def fingerprint(self) -> str:
        canonical = {
            "agent_id": self.agent_id,
            "version": self.version,
            "capabilities": sorted(self.capabilities),
            "tools": sorted(self.tools),
            "prompt_hash": hashlib.sha256(self.system_prompt.encode()).hexdigest()[:16],
        }
        return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()[:32]

    def to_port_config(self) -> ManifestConfig:
        return ManifestConfig(
            agent_id=self.agent_id,
            name=self.name,
            uid=self.uid,
            description=self.description,
            capabilities=self.capabilities,
            system_prompt=self.system_prompt,
            tools=self.tools,
            memory_scope=self.memory_scope,
            risk_level=self.risk_level,
            requires_approval=self.requires_approval,
            version=self.version,
            config_json=self.config_json,
        )


async def save_manifest(config: AgentManifestConfig) -> str:
    manifest_id = await manifest_repository.save(config.to_port_config())
    logger.info(f"agent manifest saved: {config.agent_id}")
    return manifest_id


async def load_manifest(agent_id: str, uid: str = "platform") -> ManifestRecord | None:
    return await manifest_repository.get(agent_id, uid)


async def list_manifests(uid: str | None = None) -> list[ManifestRecord]:
    return await manifest_repository.list_all(uid)


AGENT_MANIFEST_TEMPLATE = """# AgentPortCore Agent Manifest (声明式配置)
agent_id: {agent_id}
name: {name}
description: {description}

# Agent 声明的能力列表
capabilities:
  - example_capability

# 系统提示词（直接内联或引用）
system_prompt: |
  你是一个{name}...

# 需要的工具权限
tools:
  - tool_name_a
  - tool_name_b

# 记忆范围: none (不使用记忆) | semantic (语义记忆) | procedural (程序记忆) | both
memory_scope: semantic

# 风险等级 0-3
risk_level: 0

# 哪些工具调用需要人类审批
requires_approval:
  tool_name_c:
    reason: 涉及写操作
    risk_level: 2

version: "1.0.0"
"""


def generate_init_yaml(agent_id: str) -> str:
    return AGENT_MANIFEST_TEMPLATE.format(
        agent_id=agent_id,
        name=agent_id,
        description=f"{agent_id} Agent declaration",
    )
