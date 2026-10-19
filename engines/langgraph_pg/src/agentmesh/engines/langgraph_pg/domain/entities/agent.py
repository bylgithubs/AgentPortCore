from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentManifestEntity:
    """Agent manifest 校验纯逻辑。"""

    agent_slug: str
    name: str
    description: str = ""
    capabilities: list[str] = field(default_factory=list)
    system_prompt: str = ""
    tools: list[dict[str, Any]] = field(default_factory=list)
    memory_scope: str = "none"
    risk_level: int = 0
    version: str = "1.0.0"

    def compute_fingerprint(self) -> str:
        import hashlib
        import json

        canonical = json.dumps(
            {
                "agent_slug": self.agent_slug,
                "tools": sorted(self.tools, key=lambda t: t.get("name", "")),
                "system_prompt": self.system_prompt,
            },
            sort_keys=True,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()
