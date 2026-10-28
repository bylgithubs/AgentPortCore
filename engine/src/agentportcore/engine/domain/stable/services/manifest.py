from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field


@dataclass
class Fingerprint:
    manifest: dict = field(default_factory=dict)
    fingerprint: str = ""

    def __post_init__(self) -> None:
        if not self.fingerprint and self.manifest:
            self.fingerprint = self._compute(self.manifest)

    @staticmethod
    def _compute(manifest: dict) -> str:
        serialized = json.dumps(manifest, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode()).hexdigest()


class ManifestComputer:
    """Run 执行时的配置指纹计算（用于追踪 Agent 配置版本）"""

    def compute(self, agent_slug: str, context: dict) -> Fingerprint:
        manifest = {
            "agent_slug": agent_slug,
            "context_keys": sorted(context.keys()) if context else [],
            "tools_count": len((context.get("tools") or [])) if context else 0,
            "system_prompt_hash": hashlib.sha256(context.get("system_prompt", "").encode()).hexdigest()[:16]
            if context
            else "",
            "model": context.get("model", ""),
            "temperature": context.get("temperature"),
        }
        return Fingerprint(manifest=manifest)