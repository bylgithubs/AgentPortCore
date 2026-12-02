from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class StandardError(BaseModel):
    code: str = Field(description="错误代码，如 RUN_NOT_FOUND、SECURITY_VIOLATION")
    message: str
    detail: dict[str, Any] | None = None
    request_id: str | None = None


class ObjectStoreStatus(BaseModel):
    configured: str = "unknown"
    actual: str = "unknown"
    degraded: bool = False


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"] = "ok"
    service: str = "AgentPortCore"
    version: str = "0.2.0"
    uptime_seconds: float = 0.0
    active_runs: int = 0
    database: Literal["ok", "unavailable", "degraded"] = "ok"
    scheduler: Literal["ok", "unavailable"] = "ok"
    object_store: ObjectStoreStatus | None = None
    db_version: str | None = None
    db_heads_match: bool | None = None


class GraphStatsResponse(BaseModel):
    total_cached: int = 0
    hits: int = 0
    misses: int = 0
    hit_rate: float = 0.0


class AdminStatsResponse(BaseModel):
    total_runs: int = 0
    active_runs: int = 0
    total_users: int = 0
    total_projects: int = 0
    total_kbs: int = 0
    total_threads: int = 0
    plans_created: int = 0
    total_instances: int = 0
    graph_stats: GraphStatsResponse
    uptime_seconds: float = 0.0
