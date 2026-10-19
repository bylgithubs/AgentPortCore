from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class RunRequest(BaseModel):
    conversation_thread_id: str = Field(..., description="会话线程 ID，同 thread_id 的 Run 串行执行")
    uid: str = Field(..., description="用户 ID")
    agent_slug: str = Field(..., description="要执行的 Agent slug")
    engine_slug: str | None = Field(default=None, description="指定执行引擎；None 由 Gateway/Registry 决定")
    input: dict[str, Any] = Field(default_factory=dict, description="Run 输入")
    project_id: int | None = None
    runtime_scope_id: str | None = None
    max_retries: int | None = None
    parent_run_id: str | None = None
    parent_thread_id: str | None = None


class RunSummary(BaseModel):
    id: str
    conversation_thread_id: str
    agent_slug: str
    status: RunStatus
    attempt_count: int = 0
    created_at: str


class RunResponse(BaseModel):
    id: str
    conversation_thread_id: str
    uid: str
    agent_slug: str
    status: RunStatus
    run_type: str = "chat"
    attempt_count: int = 0
    max_retries: int = 2
    owner_worker_id: str | None = None
    cancel_requested: bool = False
    checkpoint_thread_id: str | None = None
    input_payload: dict[str, Any] = Field(default_factory=dict)
    execution_history: list[dict[str, Any]] = Field(default_factory=list)
    token_usage: dict[str, int] = Field(default_factory=dict)
    error_type: str | None = None
    error_message: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    created_at: str
    updated_at: str


class EngineHealth(BaseModel):
    engine_slug: str
    status: str
    scheduler_running: bool
    active_workers: int
    queued_runs: int
    active_runs: int
    db_ok: bool
    version: str = "0.1.0"
