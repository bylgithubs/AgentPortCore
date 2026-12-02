"""Phase 10+14: FederationCircuitBreaker 统一委托层 — 全部实现已迁移至 federation_circuit_v2.

本文件保留仅为 backward compat, 所有实际逻辑由 FederationCircuitBreakerV2 提供.
Phase 10 PerEngineCircuitBreaker (v1 原始实现) 已废弃, 限流功能将在 Gateway 层独立实现.
"""
from __future__ import annotations

import enum as _enum
from typing import Any


class CircuitState(str, _enum.Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class _V1CompatAdapter:
    """将 v2 singleton 适配为 v1 同步接口, 供 gateway.py / core.py 调用."""

    def __init__(self, v2: Any) -> None:
        self._v2 = v2

    def allow(self, engine_id: str) -> bool:
        return self._v2.allow(engine_id)

    def consume_token(self, engine_id: str, tokens: int = 1) -> bool:
        return self._v2.consume_token(engine_id, tokens)

    def record_success(self, engine_id: str) -> None:
        self._v2.record_success_sync(engine_id)

    def record_failure(self, engine_id: str) -> None:
        self._v2.record_failure_sync(engine_id)

    def state_of(self, engine_id: str) -> CircuitState:
        return CircuitState(self._v2.state_of(engine_id).lower())

    def diagnostics(self) -> dict[str, Any]:
        return self._v2.diagnostics()


def get_federation_circuit() -> _V1CompatAdapter:
    from agentportcore.engine.domain.dynamic.services.federation_circuit_v2 import (
        FederationCircuitBreakerV2,
    )
    return _V1CompatAdapter(FederationCircuitBreakerV2.instance())
