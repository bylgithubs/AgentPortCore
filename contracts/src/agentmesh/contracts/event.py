from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class StreamEvent(BaseModel):
    event_type: str = Field(
        ..., description="事件类型: chunk, tool_call, tool_result, checkpoint, error, run_completed, run_failed"
    )
    payload: dict[str, Any] = Field(default_factory=dict)
    run_id: str
    thread_id: str | None = None
    seq: int = 0
    timestamp: str | None = None
