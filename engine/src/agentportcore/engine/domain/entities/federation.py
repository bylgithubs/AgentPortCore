"""Phase 14: Federation 领域实体.

提供跨层共享的 Federation Circuit + Snapshot + Health 结果实体.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

CircuitState = Literal["CLOSED", "OPEN", "HALF_OPEN"]


@dataclass
class RemoteExecutionSnapshot:
    """Phase 14: 熔断时抓取远端 Engine 当前执行状态."""
    engine_id: str
    run_ids: list[str] = field(default_factory=list)
    running_node_ids: list[str] = field(default_factory=list)
    checkpoint_ts: float | None = None
    blackboard_summary: dict[str, Any] = field(default_factory=dict)
    captured_at: float = field(default_factory=time.time)
    success: bool = True
    error: str = ""


@dataclass
class FederationHealthResult:
    """Phase 14: HALF_OPEN 健康探测结果."""
    engine_id: str
    latency_ms: float = 0.0
    reachable: bool = True
    error: str = ""
    tested_at: float = field(default_factory=time.time)


@dataclass
class FederationRouteDecision:
    """Phase 14: FederationRouter route_node 决策结果."""
    local_agent_slug: str | None = None
    remote_engine_id: str | None = None
    remote_agent_slug: str | None = None
    circuit_triggered: bool = False
    fallback_reason: str = ""
