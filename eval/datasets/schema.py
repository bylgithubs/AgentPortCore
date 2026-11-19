"""统一样本 Schema。

所有评测样本（L1/L2/L3）共用同一 JSONL Schema，保证加载器、运行器、
差分引擎可以无差别处理。字段设计与实施文档 3.3 节一致。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

LEVEL_L1 = "l1"
LEVEL_L2 = "l2"
LEVEL_L3 = "l3"
LEVELS = (LEVEL_L1, LEVEL_L2, LEVEL_L3)


@dataclass
class EvalSample:
    sample_id: str
    level: str
    tags: list[str] = field(default_factory=list)
    query: str = ""
    input_payload: dict[str, Any] = field(default_factory=dict)
    expected: dict[str, Any] = field(default_factory=dict)
    criteria: list[str] = field(default_factory=list)
    threshold: float = 0.7
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.level not in LEVELS:
            raise ValueError(f"invalid level: {self.level!r}, expected one of {LEVELS}")
        if not self.sample_id:
            self.sample_id = uuid.uuid4().hex
        self.metadata.setdefault("created_at", time.time())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json_line(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalSample:
        return cls(
            sample_id=data.get("sample_id") or uuid.uuid4().hex,
            level=data["level"],
            tags=list(data.get("tags") or []),
            query=data.get("query") or "",
            input_payload=dict(data.get("input_payload") or {}),
            expected=dict(data.get("expected") or {}),
            criteria=list(data.get("criteria") or []),
            threshold=float(data.get("threshold", 0.7)),
            metadata=dict(data.get("metadata") or {}),
        )


def new_sample_id() -> str:
    return uuid.uuid4().hex


def write_jsonl(samples: list[EvalSample], path: str) -> int:
    import os

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(s.to_json_line())
            f.write("\n")
    return len(samples)
