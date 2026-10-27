from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any

HANDOFF_SCHEMA_VERSION = "v1"


@dataclass
class HandOffContext:
    """HANDOFF 模式下的上下文传递载荷.

    完整 payload, 包含:
    - schema_version: 协议版本, 用于向后兼容
    - handoff_from: 来源 DagNode.node_id
    - handoff_to:   目标 DagNode.node_id (可选, 运行时由执行引擎填充)
    - agent_slug:   当前 AgentManifest slug
    - context:      传递的上下文 dict (可序列化)
    - checkpoint_id: 可选, 引用外部 CheckpointStore checkpoint
    - metadata:     附加元数据 (handoff 原因, 耗时等)
    - handoff_at:   时间戳
    - handoff_id:   唯一标识, 用于幂等防止重复 handoff
    """

    handoff_from: str
    agent_slug: str
    context: dict[str, Any] = field(default_factory=dict)
    handoff_to: str | None = None
    checkpoint_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    handoff_at: float = field(default_factory=time.time)
    handoff_id: str = ""
    schema_version: str = HANDOFF_SCHEMA_VERSION

    def _ensure_id(self) -> str:
        if not self.handoff_id:
            import hashlib

            raw = f"{self.handoff_from}|{self.agent_slug}|{self.handoff_at}"
            self.handoff_id = hashlib.sha256(raw.encode()).hexdigest()[:16]
        return self.handoff_id

    def to_dict(self) -> dict[str, Any]:
        self._ensure_id()
        result = asdict(self)
        return result

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, default=str)

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, strict: bool = False) -> HandOffContext:
        version = data.get("schema_version", HANDOFF_SCHEMA_VERSION)
        if version != HANDOFF_SCHEMA_VERSION:
            msg = (
                f"HandOff schema version mismatch: got {version}, "
                f"expected {HANDOFF_SCHEMA_VERSION}"
            )
            if strict:
                raise ValueError(msg)
            import warnings

            warnings.warn(msg, stacklevel=2)
        return cls(
            handoff_from=data.get("handoff_from", ""),
            agent_slug=data.get("agent_slug", ""),
            context=data.get("context", {}),
            handoff_to=data.get("handoff_to"),
            checkpoint_id=data.get("checkpoint_id"),
            metadata=data.get("metadata", {}),
            handoff_at=data.get("handoff_at", time.time()),
            handoff_id=data.get("handoff_id", ""),
            schema_version=version,
        )


class HandOffSerializer:
    """HANDOFF 模式上下文序列化器 — JSON 协议."""

    def serialize(self, handoff: HandOffContext) -> str:
        return handoff.to_json()

    def deserialize(self, raw: str) -> HandOffContext:
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError(f"invalid handoff payload: {exc}") from exc
        return HandOffContext.from_dict(data)

    @staticmethod
    def from_blackboard_snapshot(
        handoff_from: str,
        agent_slug: str,
        snapshot: dict[str, Any],
        handoff_to: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> HandOffContext:
        payload = {k: v for k, v in snapshot.items() if k != "version"}
        return HandOffContext(
            handoff_from=handoff_from,
            agent_slug=agent_slug,
            handoff_to=handoff_to,
            context=payload,
            metadata=metadata or {},
        )
