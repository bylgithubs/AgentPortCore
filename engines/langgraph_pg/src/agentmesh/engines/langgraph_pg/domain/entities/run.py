from __future__ import annotations

from enum import StrEnum
from typing import Any


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


TERMINAL_STATUSES = {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED}
NON_TERMINAL_STATUSES = {RunStatus.QUEUED, RunStatus.RUNNING}


class RunEntity:
    """Run 状态机纯逻辑。零外部依赖。"""

    def __init__(
        self,
        run_id: str,
        conversation_thread_id: str,
        uid: str,
        agent_slug: str,
        status: RunStatus = RunStatus.QUEUED,
        attempt_count: int = 0,
        max_retries: int = 2,
        owner_worker_id: str | None = None,
        cancel_requested: bool = False,
        checkpoint_thread_id: str | None = None,
        input_payload: dict[str, Any] | None = None,
    ):
        self.id = run_id
        self.conversation_thread_id = conversation_thread_id
        self.uid = uid
        self.agent_slug = agent_slug
        self.status = status
        self.attempt_count = attempt_count
        self.max_retries = max_retries
        self.owner_worker_id = owner_worker_id
        self.cancel_requested = cancel_requested
        self.checkpoint_thread_id = checkpoint_thread_id
        self.input_payload = input_payload or {}

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    @property
    def can_retry(self) -> bool:
        return self.attempt_count < self.max_retries

    def mark_queued(self) -> None:
        self.status = RunStatus.QUEUED
        self.owner_worker_id = None

    def mark_running(self, worker_id: str) -> None:
        self.status = RunStatus.RUNNING
        self.owner_worker_id = worker_id

    def mark_completed(self) -> None:
        self.status = RunStatus.COMPLETED

    def mark_failed(self) -> None:
        self.status = RunStatus.FAILED

    def mark_cancelled(self) -> None:
        self.status = RunStatus.CANCELLED

    def mark_interrupted(self) -> None:
        self.status = RunStatus.INTERRUPTED

    def request_cancel(self) -> None:
        self.cancel_requested = True

    def increment_attempt(self) -> None:
        self.attempt_count += 1

    def claimable(self, worker_id: str | None = None) -> bool:
        """判断是否可以被某个 Worker 抢占 lease。"""
        if self.cancel_requested:
            return False
        if self.is_terminal:
            return False
        if self.status == RunStatus.QUEUED:
            return True
        return not (self.status == RunStatus.RUNNING and self.owner_worker_id and worker_id != self.owner_worker_id)


class RetryStrategy:
    """重试分级纯逻辑。"""

    def __init__(self, max_retries: int = 2):
        self.max_retries = max_retries

    def classify_error(self, exc: Exception) -> str:
        if isinstance(exc, RetryableRunError):
            return "retryable"
        if isinstance(exc, NonRetryableRunError):
            return "non_retryable"
        if isinstance(exc, RuntimeCleanupPendingError):
            return "cleanup_pending"
        if hasattr(exc, "__class__") and exc.__class__.__name__ in (
            "OperationalError",
            "ConnectionError",
            "TimeoutError",
        ):
            return "retryable"
        return "non_retryable"

    def should_retry(self, entity: RunEntity, exc: Exception) -> bool:
        classification = self.classify_error(exc)
        if classification == "non_retryable":
            return False
        return entity.can_retry


class RetryableRunError(Exception):
    pass


class NonRetryableRunError(Exception):
    pass


class RuntimeCleanupPendingError(RetryableRunError):
    def __init__(self, cleanup_reason: str = ""):
        super().__init__(f"Runtime cleanup pending: {cleanup_reason}")
        self.cleanup_reason = cleanup_reason
