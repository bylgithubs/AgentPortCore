from __future__ import annotations

import enum

_TRANSITIONS: dict[RunStatus, set[RunStatus]] = {}


class RunStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"

    def can_transition_to(self, target: RunStatus) -> bool:
        if self.is_terminal:
            retryable = {RunStatus.FAILED, RunStatus.INTERRUPTED}
            return bool(self in retryable and target == RunStatus.QUEUED)
        allowed = _TRANSITIONS.get(self, set())
        if not allowed:
            return False
        return target in allowed

    def transition_to(self, target: RunStatus) -> RunStatus:
        if not self.can_transition_to(target):
            raise ValueError(
                f"Illegal RunStatus transition: {self.value} -> {target.value}. "
                f"Terminal states cannot transition except FAILED/INTERRUPTED -> QUEUED (retry)."
            )
        return target

    @property
    def is_terminal(self) -> bool:
        return self in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED)

    @property
    def is_active(self) -> bool:
        return self in (RunStatus.QUEUED, RunStatus.RUNNING)


_TRANSITIONS = {
    RunStatus.QUEUED: {RunStatus.RUNNING, RunStatus.CANCELLED, RunStatus.FAILED},
    RunStatus.RUNNING: {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED},
    RunStatus.COMPLETED: set(),
    RunStatus.FAILED: {RunStatus.QUEUED},
    RunStatus.CANCELLED: set(),
    RunStatus.INTERRUPTED: {RunStatus.QUEUED, RunStatus.RUNNING},
}


class RunType(enum.StrEnum):
    CHAT = "chat"
    PLAN_EXECUTE = "plan_execute"
    FULL_ORCHESTRATION = "full_orchestration"
    SEQUENTIAL = "sequential"
    DAG = "dag"
