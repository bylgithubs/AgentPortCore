from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from agentportcore.engine.domain.entities.run_input import RunInputPayload
from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel
from agentportcore.engine.domain.value_objects.run_status import RunStatus, RunType


@dataclass
class Run:
    id: UUID = field(default_factory=uuid4)
    uid: str = ""
    project_id: str | None = None
    conversation_thread_id: str | None = None
    agent_slug: str = ""
    instance_id: str | None = None
    status: RunStatus = RunStatus.QUEUED
    run_type: RunType = RunType.CHAT
    owner_worker_id: str | None = None
    lease_expires_at: datetime | None = None
    input_payload: dict[str, Any] = field(default_factory=dict)
    plan_type: str | None = None
    plan_data: dict[str, Any] = field(default_factory=dict)
    complexity_level: ComplexityLevel = ComplexityLevel.L2_MODERATE
    output_preview: str = ""
    error_type: str | None = None
    error_message: str | None = None
    checkpoint_thread_id: str | None = None
    checkpoint_ref: str | None = None
    manifest: dict[str, Any] = field(default_factory=dict)
    manifest_fingerprint: str = ""
    execution_history: list[dict[str, Any]] = field(default_factory=list)
    created_by_run_id: UUID | None = None
    subagent_depth: int = 0
    subagent_thread_relation_id: str | None = None
    replan_count: int = 0
    resume_from_run_id: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None
    token_usage: dict[str, Any] = field(default_factory=dict)

    @property
    def attempt_count(self) -> int:
        return len(self.execution_history)

    @property
    def last_attempt_no(self) -> int:
        if not self.execution_history:
            return 0
        return self.execution_history[-1].get("attempt_no", 0)

    @property
    def duration_ms(self) -> float | None:
        if self.started_at is None:
            return None
        end = self.completed_at or datetime.now(UTC)
        return (end - self.started_at).total_seconds() * 1000

    def resume_from(self, previous: Run) -> None:
        self.resume_from_run_id = previous.id
        self.status = RunStatus.QUEUED
        self.started_at = None
        self.completed_at = None
        self.error_type = None
        self.error_message = None
        self.execution_history = list(previous.execution_history)
        self.replan_count = previous.replan_count

    @property
    def parsed_input(self) -> RunInputPayload:
        """将 input_payload dict 解析为结构化的 RunInputPayload。"""
        return RunInputPayload.from_dict(self.input_payload)
