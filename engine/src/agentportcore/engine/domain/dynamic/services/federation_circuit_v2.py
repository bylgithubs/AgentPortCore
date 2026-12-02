"""Phase 14: FederationCircuitBreakerV2 — 带状态快照 + Agent 粒度 + 自动恢复.

熔断状态机:
  CLOSED ──失败数≥threshold──▶ OPEN
     ▲                         │
     │                         ▼ 半开探测
     │                      HALF_OPEN
     │                         │
     └────恢复成功◀────────────┘

熔断粒度: (engine_id, agent_slug) — 而非 engine_id 整体.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from agentportcore.engine.domain.entities.federation import (
    CircuitState,
    FederationHealthResult,
    RemoteExecutionSnapshot,
)
from loguru import logger


@dataclass
class _CircuitStateData:
    state: CircuitState = "CLOSED"
    failure_count: int = 0
    success_count: int = 0
    last_failure_at: float = 0.0
    last_success_at: float = 0.0
    opened_at: float = 0.0
    half_open_probe_count: int = 0
    last_probe_at: float = 0.0
    consecutive_probe_success: int = 0
    snapshot: RemoteExecutionSnapshot | None = None


def _get_settings() -> Any:
    try:
        from agentportcore.engine.config.settings import get_settings
        return get_settings()
    except Exception:
        class _Fallback:
            federation_circuit_v2_enabled = True
            federation_circuit_probe_interval_seconds = 30
            federation_circuit_probe_timeout_ms = 1000
            federation_snapshot_on_circuit_open = True
        return _Fallback()


class FederationCircuitBreakerV2:
    """Phase 14: Agent 粒度熔断器 + 状态快照 + 自动恢复."""

    _INSTANCE: FederationCircuitBreakerV2 | None = None

    def __init__(self) -> None:
        self._states: dict[str, _CircuitStateData] = {}
        self._lock = asyncio.Lock()
        self._probe_tasks: dict[str, asyncio.Task[Any]] = {}

    @classmethod
    def instance(cls) -> FederationCircuitBreakerV2:
        if cls._INSTANCE is None:
            cls._INSTANCE = FederationCircuitBreakerV2()
        return cls._INSTANCE

    @classmethod
    def get_breaker(cls) -> Any:
        """Item 2: v2/v1 智能选择 —— 根据 settings.federation_circuit_v2_enabled 返回对应 breaker."""
        try:
            from agentportcore.engine.config.settings import get_settings
            _s = get_settings()
            if getattr(_s, "federation_circuit_v2_enabled", True):
                return cls.instance()
        except Exception:
            pass
        try:
            from agentportcore.engine.domain.dynamic.services.federation_circuit import FederationCircuitBreaker
            return FederationCircuitBreaker.instance()
        except Exception:
            return cls.instance()

    def _key(self, engine_id: str, agent_slug: str | None = None) -> str:
        return f"{engine_id}:{agent_slug or '*'}"

    def is_open(self, engine_id: str, agent_slug: str | None = None) -> bool:
        """检查 (engine_id, agent_slug) 是否熔断.

        支持 Agent 粒度: 优先查 agent_slug 精确匹配, 未找到则退化为 engine_id 粒度.
        """
        key = self._key(engine_id, agent_slug)
        fallback_key = self._key(engine_id, None)
        data = self._states.get(key) or self._states.get(fallback_key)
        if data is None:
            return False
        return data.state == "OPEN"

    def allow(self, engine_id: str) -> bool:
        """同步兼容 v1 接口 — 仅检查是否 OPEN."""
        return not self.is_open(engine_id)

    def consume_token(self, engine_id: str, tokens: int = 1) -> bool:
        """同步兼容 v1 接口 — v2 无令牌桶, 直接返回 allow()."""
        return self.allow(engine_id)

    def diagnostics(self) -> dict[str, Any]:
        """同步兼容 v1 diagnostics()."""
        return {
            "enabled": True,
            "engines": self.all_states(),
            "v2": True,
        }

    def state_of(self, engine_id: str) -> CircuitState:
        return self.get_state(engine_id)

    def record_success_sync(self, engine_id: str) -> None:
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(self.record_success(engine_id))
                return
        except Exception:
            pass
        try:
            asyncio.run(self.record_success(engine_id))
        except Exception:
            pass

    def record_failure_sync(self, engine_id: str) -> None:
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(self.record_failure(engine_id))
                return
        except Exception:
            pass
        try:
            asyncio.run(self.record_failure(engine_id))
        except Exception:
            pass

    def get_state(self, engine_id: str, agent_slug: str | None = None) -> CircuitState:
        key = self._key(engine_id, agent_slug)
        fallback_key = self._key(engine_id, None)
        data = self._states.get(key) or self._states.get(fallback_key)
        if data is None:
            return "CLOSED"
        return data.state

    async def record_failure(self, engine_id: str, agent_slug: str | None = None, error: str = "") -> None:
        settings = _get_settings()
        key = self._key(engine_id, agent_slug)
        async with self._lock:
            data = self._states.setdefault(key, _CircuitStateData())
            data.failure_count += 1
            data.last_failure_at = time.time()

            threshold = getattr(settings, "federation_circuit_breaker_failure_threshold", 5)
            if data.failure_count >= threshold and data.state != "OPEN":
                await self._open_circuit(engine_id, agent_slug, data)

    async def record_success(self, engine_id: str, agent_slug: str | None = None) -> None:
        _get_settings()
        key = self._key(engine_id, agent_slug)
        async with self._lock:
            data = self._states.setdefault(key, _CircuitStateData())
            data.success_count += 1
            data.last_success_at = time.time()

            if data.state == "HALF_OPEN":
                data.consecutive_probe_success += 1
                if data.consecutive_probe_success >= 3:
                    await self._close_circuit(engine_id, agent_slug, data)

    async def _publish_event(self, event_type: str, engine_id: str, agent_slug: str | None, data: _CircuitStateData) -> None:
        try:
            from agentportcore.engine.infrastructure.event_bus.pg_event_bus import MemoryEventBus
            bus = MemoryEventBus.instance() if hasattr(MemoryEventBus, "instance") else None
            if bus is None:
                return
            await bus.publish(
                run_id="federation",
                event_type=event_type,
                payload={
                    "engine_id": engine_id,
                    "agent_slug": agent_slug,
                    "state": data.state,
                    "failure_count": data.failure_count,
                    "success_count": data.success_count,
                },
            )
        except Exception:
            pass

    async def _open_circuit(
        self, engine_id: str, agent_slug: str | None, data: _CircuitStateData,
    ) -> None:
        settings = _get_settings()
        data.state = "OPEN"
        data.opened_at = time.time()
        logger.warning("FederationCircuit OPEN engine=%s agent=%s failures=%d",
                       engine_id, agent_slug or "*", data.failure_count)

        await self._publish_event("federation.circuit.opened", engine_id, agent_slug, data)

        if settings.federation_snapshot_on_circuit_open:
            try:
                data.snapshot = await self.snapshot_remote_execution(engine_id)
            except Exception as exc:
                logger.debug("FederationCircuit snapshot skipped: %s", exc)

        probe_task = asyncio.create_task(self._auto_probe_loop(engine_id, agent_slug))
        self._probe_tasks[self._key(engine_id, agent_slug)] = probe_task

    async def _close_circuit(
        self, engine_id: str, agent_slug: str | None, data: _CircuitStateData,
    ) -> None:
        data.state = "CLOSED"
        data.failure_count = 0
        data.consecutive_probe_success = 0
        logger.info("FederationCircuit CLOSED engine=%s agent=%s", engine_id, agent_slug or "*")
        await self._publish_event("federation.circuit.closed", engine_id, agent_slug, data)

    async def _auto_probe_loop(self, engine_id: str, agent_slug: str | None) -> None:
        """HALF_OPEN 探测循环: 定期调用 health probe, 检测恢复."""
        settings = _get_settings()
        interval = settings.federation_circuit_probe_interval_seconds

        while True:
            await asyncio.sleep(interval)
            key = self._key(engine_id, agent_slug)

            async with self._lock:
                data = self._states.get(key)
                if data is None or data.state != "OPEN":
                    break
                data.state = "HALF_OPEN"
                data.last_probe_at = time.time()
                data.half_open_probe_count += 1

            result = await self.auto_restore_probe(engine_id)

            async with self._lock:
                data = self._states.get(key)
                if data is None:
                    break
                data.consecutive_probe_success = data.consecutive_probe_success + (1 if result.reachable else 0)
                if result.reachable:
                    if data.consecutive_probe_success >= 3:
                        await self._close_circuit(engine_id, agent_slug, data)
                        break
                    else:
                        data.state = "OPEN"  # 继续探测
                else:
                    data.consecutive_probe_success = 0
                    data.state = "OPEN"

    async def snapshot_remote_execution(self, engine_id: str) -> RemoteExecutionSnapshot:
        """Phase 14: 通过 Federation Gateway 抓取远端 Engine 执行快照."""
        try:
            from agentportcore.engine.infrastructure.federation.gateway import FederationGateway
            gateway = FederationGateway.instance() if hasattr(FederationGateway, "instance") else FederationGateway()
            return await gateway.invoke_snapshot(engine_id)
        except Exception as exc:
            logger.debug("snapshot_remote_execution fallback: %s", exc)
            return RemoteExecutionSnapshot(
                engine_id=engine_id, success=False, error=str(exc),
            )

    async def auto_restore_probe(self, engine_id: str) -> FederationHealthResult:
        """Phase 14: 轻量级健康探测 (复用 Federation 签名头)."""
        settings = _get_settings()
        timeout = settings.federation_circuit_probe_timeout_ms / 1000
        start = time.time()
        try:
            from agentportcore.engine.infrastructure.federation.gateway import FederationGateway
            gateway = FederationGateway.instance() if hasattr(FederationGateway, "instance") else FederationGateway()
            result = await asyncio.wait_for(
                gateway.invoke_health_probe(engine_id), timeout=timeout,
            )
            latency = (time.time() - start) * 1000
            return FederationHealthResult(
                engine_id=engine_id, latency_ms=latency,
                reachable=getattr(result, "reachable", True) if hasattr(result, "reachable") else True,
            )
        except TimeoutError:
            return FederationHealthResult(engine_id=engine_id, reachable=False, error="timeout")
        except Exception as exc:
            return FederationHealthResult(engine_id=engine_id, reachable=False, error=str(exc))

    def all_states(self) -> dict[str, dict[str, Any]]:
        return {
            k: {
                "state": v.state,
                "failure_count": v.failure_count,
                "success_count": v.success_count,
                "opened_at": v.opened_at,
                "half_open_probe_count": v.half_open_probe_count,
                "snapshot_engine_id": getattr(v.snapshot, "engine_id", None) if v.snapshot else None,
            }
            for k, v in self._states.items()
        }
