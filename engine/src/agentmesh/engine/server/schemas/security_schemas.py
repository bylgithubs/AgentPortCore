from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class SecurityHealthResponse(BaseModel):
    rls: Literal["ok", "unavailable"] = "ok"
    status: str = "healthy"
    error: str | None = None


class SandboxSessionsResponse(BaseModel):
    sessions: list[dict]
