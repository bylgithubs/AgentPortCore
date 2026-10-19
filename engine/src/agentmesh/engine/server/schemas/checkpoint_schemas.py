from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class CheckpointSaveRequest(BaseModel):
    thread_id: str
    checkpoint_id: str
    state: dict[str, Any]
    full: bool = False


class CheckpointLoadRequest(BaseModel):
    thread_id: str
    checkpoint_id: str | None = None


class CheckpointDeleteRequest(BaseModel):
    thread_id: str
    checkpoint_id: str
