"""Plan 领域实体 — PlanningPort 操作的强类型模型。

替换之前的裸 dict {"steps": [...]} 存储格式:
  - PlanStep: 单步执行单元 (agent / description / status / depends_on / metadata)
  - PlanEntity: 完整计划 (steps + waves + plan_type + complexity ...)

持久化时通过 model_dump() → dict, 恢复时 model_validate(dict) → Entity,
对接 PostgresSaver / JSONB / SQLite 都通用。
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    PAUSED = "paused"


class PlanStatus(StrEnum):
    PENDING = "pending"
    EXECUTING = "executing"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class PlanStep(BaseModel):
    """计划中的单个执行步骤。"""

    model_config = ConfigDict(extra="allow")

    step_id: str
    agent: str | None = None
    description: str | None = None
    action: str | None = None
    status: StepStatus = StepStatus.PENDING
    depends_on: list[str] = Field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    latency_ms: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    wave: int = 0

    def to_bare_dict(self) -> dict[str, Any]:
        d = self.model_dump()
        d["status"] = d["status"].value if isinstance(d["status"], StepStatus) else d["status"]
        return d

    @classmethod
    def from_bare_dict(cls, data: dict[str, Any]) -> PlanStep:
        return cls.model_validate(data)


class PlanEntity(BaseModel):
    """完整计划实体 — 包含 steps + 运行时元数据。"""

    model_config = ConfigDict(extra="allow")

    plan_id: str | None = None
    steps: list[PlanStep] = Field(default_factory=list)
    waves: list[list[str]] = Field(default_factory=list)
    plan_type: str = "langgraph_wave_parallel"
    complexity_level: str = "L2"
    verify_step_id: str | None = None
    status: PlanStatus = PlanStatus.PENDING
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC).replace(tzinfo=None))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC).replace(tzinfo=None))
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def step_ids(self) -> list[str]:
        return [s.step_id for s in self.steps]

    @property
    def step_count(self) -> int:
        return len(self.steps)

    def get_step(self, step_id: str) -> PlanStep | None:
        for s in self.steps:
            if s.step_id == step_id:
                return s
        return None

    def insert_step(self, step: PlanStep | dict[str, Any], after_step_id: str | None = None) -> PlanStep:
        if isinstance(step, dict):
            step = PlanStep.from_bare_dict(step)
        if step.step_id in self.step_ids:
            return step
        if after_step_id is None:
            self.steps.append(step)
        else:
            for i, s in enumerate(self.steps):
                if s.step_id == after_step_id:
                    self.steps.insert(i + 1, step)
                    break
            else:
                self.steps.append(step)
        self._touch()
        return step

    def delete_step(self, step_id: str) -> bool:
        before = len(self.steps)
        self.steps = [s for s in self.steps if s.step_id != step_id]
        if len(self.steps) < before:
            self._touch()
            return True
        return False

    def replace_step(self, step_id: str, new_step: PlanStep | dict[str, Any]) -> bool:
        if isinstance(new_step, dict):
            data = dict(new_step)
            data["step_id"] = step_id
            new_step = PlanStep.from_bare_dict(data)
        else:
            new_step.step_id = step_id
        for i, s in enumerate(self.steps):
            if s.step_id == step_id:
                self.steps[i] = new_step
                self._touch()
                return True
        return False

    def reorder_steps(self, new_order: list[str]) -> None:
        step_map = {s.step_id: s for s in self.steps}
        self.steps = [step_map[sid] for sid in new_order if sid in step_map]
        self._touch()

    def mark_step(
        self, step_id: str, status: StepStatus, result: dict[str, Any] | None = None, error: str | None = None
    ) -> bool:
        step = self.get_step(step_id)
        if step is None:
            return False
        step.status = status
        if result is not None:
            step.result = result
        if error is not None:
            step.error = error
        self._touch()
        return True

    def to_bare_dict(self) -> dict[str, Any]:
        d = self.model_dump()
        d["status"] = d["status"].value if isinstance(d["status"], PlanStatus) else d["status"]
        for s in d["steps"]:
            s["status"] = s["status"].value if isinstance(s.get("status"), StepStatus) else s.get("status")
        d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else None
        d["updated_at"] = d["updated_at"].isoformat() if d.get("updated_at") else None
        return d

    @classmethod
    def from_bare_dict(cls, data: dict[str, Any]) -> PlanEntity:
        cleaned = dict(data)
        cleaned.pop("created_at", None)
        cleaned.pop("updated_at", None)
        raw_status = cleaned.get("status")
        if isinstance(raw_status, str):
            try:
                cleaned["status"] = PlanStatus(raw_status)
            except ValueError:
                cleaned["status"] = PlanStatus.PENDING
        steps = cleaned.get("steps")
        if isinstance(steps, list):
            for s in steps:
                if isinstance(s, dict) and isinstance(s.get("status"), str):
                    try:
                        s["status"] = StepStatus(s["status"])
                    except ValueError:
                        s["status"] = StepStatus.PENDING
        return cls.model_validate(cleaned)

    def _touch(self) -> None:
        self.updated_at = datetime.now(UTC).replace(tzinfo=None)
