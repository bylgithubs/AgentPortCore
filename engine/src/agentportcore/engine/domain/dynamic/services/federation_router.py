"""FederationRouter — L4 级跨引擎子任务联邦路由。

双核心六边形架构 (DCHA) Layer 1 领域核心动态域组件:
  - SemanticPortImpl L4 级 decompose() 调用 route_task() 做联邦分配
  - 按 engine_type 匹配 endpoint，加权最小并发负载均衡
  - 完整 fallback: 类型无匹配 → 任意 healthy → fallback_engine 硬编码

增强版 v2: 新增 route_task() 完整方法 + 按 engine_type 匹配 + fallback + 负载均衡权重.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field


def _get_fed_hist():
    try:
        from agentportcore.contracts.observability.metrics import ensure_metrics as _ensure

        return _ensure()["histograms"].get("federation_router_duration")
    except Exception:
        return None


@dataclass
class EngineEndpoint:
    engine_id: str
    base_url: str
    engine_type: str = "general"
    weight: float = 1.0
    healthy: bool = True
    concurrency: int = 0
    last_heartbeat: float = field(default_factory=time.time)


class FederationRouter:
    """L4 联邦路由 — 跨引擎子任务分配。

    路由优先级:
      1. 精确 engine_type 匹配的 healthy endpoint
      2. 任意 healthy endpoint（general 类型兜底）
      3. fallback_engine 硬编码（最后降级）
    """

    FALLBACK_ENGINE_ID = "local_default"
    FALLBACK_ENGINE_URL = "http://localhost:8080"
    HEARTBEAT_TIMEOUT_S = 300.0

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._endpoints: dict[str, EngineEndpoint] = {}
        self._logger = logger or logging.getLogger(__name__)

    def register(self, endpoint: EngineEndpoint) -> None:
        self._endpoints[endpoint.engine_id] = endpoint
        self._logger.info(
            "FederationRouter registered engine=%s type=%s at %s",
            endpoint.engine_id,
            endpoint.engine_type,
            endpoint.base_url,
        )

    def unregister(self, engine_id: str) -> None:
        self._endpoints.pop(engine_id, None)

    def list_healthy(self) -> list[EngineEndpoint]:
        self._mark_stale_unhealthy()
        return [e for e in self._endpoints.values() if e.healthy]

    def _mark_stale_unhealthy(self) -> None:
        now = time.time()
        for ep in self._endpoints.values():
            if ep.healthy and (now - ep.last_heartbeat > self.HEARTBEAT_TIMEOUT_S):
                ep.healthy = False
                self._logger.warning("Engine %s heartbeat stale → marked unhealthy", ep.engine_id)

    def route_node(self, node_id: str, agent_slug: str) -> EngineEndpoint | None:
        """旧 API — 无 healthy endpoint 时返回 None（向后兼容）。"""
        self._mark_stale_unhealthy()
        healthy = self.list_healthy()
        if not healthy:
            return None
        chosen = min(healthy, key=lambda e: e.concurrency / max(e.weight, 0.01))
        self._assign(chosen)
        return chosen

    def route_task(
        self,
        task_desc: str,
        agent_type: str = "general",
        preferred_engine: str | None = None,
    ) -> EngineEndpoint:
        """L4 级完整路由 — 支持 engine_type 匹配 + 加权负载均衡 + 自动 fallback.

        Args:
            task_desc: 任务描述（用于日志）
            agent_type: agent 类型 / engine_type 偏好（"general", "llm", "code", "sandbox"）
            preferred_engine: 优先指定的 engine_id

        Returns:
            EngineEndpoint 实例，永远不会返回 None（最坏情况返回 fallback）。
        """
        _t0 = time.time()
        _t0 = time.time()
        self._mark_stale_unhealthy()

        if preferred_engine and preferred_engine in self._endpoints:
            ep = self._endpoints[preferred_engine]
            if ep.healthy:
                self._assign(ep)
                return ep

        exact_match = [
            e
            for e in self._endpoints.values()
            if e.healthy and (e.engine_type == agent_type or e.engine_type == "general")
        ]

        chosen: EngineEndpoint
        if exact_match:
            chosen = min(exact_match, key=lambda e: e.concurrency / max(e.weight, 0.01))
        elif self._endpoints:
            all_healthy = [e for e in self._endpoints.values() if e.healthy]
            if all_healthy:
                chosen = min(all_healthy, key=lambda e: e.concurrency / max(e.weight, 0.01))
            else:
                chosen = self._fallback_endpoint()
        else:
            chosen = self._fallback_endpoint()

        self._assign(chosen)
        self._logger.info(
            "FederationRouter routed task=%s type=%s → engine=%s url=%s",
            task_desc,
            agent_type,
            chosen.engine_id,
            chosen.base_url,
        )
        hist = _get_fed_hist()
        if hist is not None:
            try:
                hist.labels(level="L4").observe(time.time() - _t0)
            except Exception:
                pass
        return chosen

    def _assign(self, ep: EngineEndpoint) -> None:
        ep.concurrency += 1
        ep.last_heartbeat = time.time()

    def _fallback_endpoint(self) -> EngineEndpoint:
        return EngineEndpoint(
            engine_id=self.FALLBACK_ENGINE_ID,
            base_url=self.FALLBACK_ENGINE_URL,
            engine_type="general",
            healthy=True,
        )

    def release(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].concurrency = max(0, self._endpoints[engine_id].concurrency - 1)

    def mark_unhealthy(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].healthy = False
            self._logger.warning("Engine %s marked unhealthy", engine_id)

    def mark_healthy(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].healthy = True
            self._endpoints[engine_id].last_heartbeat = time.time()
