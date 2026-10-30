from __future__ import annotations

import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentCapabilitySnapshot:
    slug: str
    instance_id: str | None = None
    success_count_24h: int = 0
    fail_count_24h: int = 0
    avg_latency_ms: float = 0.0
    last_seen_ts: float = 0.0
    runtime_load: float = 0.0
    capabilities: list[str] = field(default_factory=list)

    @property
    def success_rate(self) -> float:
        total = self.success_count_24h + self.fail_count_24h
        return self.success_count_24h / total if total > 0 else 0.5


class AgentCapabilityGraph:
    """Phase 4: 运行时 Agent 能力图谱.

    维护所有实例的实时 success_rate / latency / load,
    供 InstanceSelector + Replanner S2 做动态 fallback 选择.

    默认关闭 (enable_runtime_registry=False), 开启后零额外依赖.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._snapshots: dict[str, AgentCapabilitySnapshot] = {}
        self._history: dict[str, list[tuple[float, bool, float]]] = defaultdict(list)

    def record_execution(
        self,
        *,
        slug: str,
        instance_id: str | None,
        success: bool,
        latency_ms: float,
    ) -> None:
        key = f"{slug}:{instance_id}" if instance_id else slug
        now = time.time()
        with self._lock:
            snap = self._snapshots.get(key)
            if snap is None:
                snap = AgentCapabilitySnapshot(slug=slug, instance_id=instance_id)
                self._snapshots[key] = snap

            snap.last_seen_ts = now
            if success:
                snap.success_count_24h += 1
            else:
                snap.fail_count_24h += 1

            hist = self._history[key]
            hist.append((now, success, latency_ms))
            cutoff = now - 86400
            self._history[key] = [h for h in hist if h[0] >= cutoff]

            recent = self._history[key]
            if recent:
                snap.avg_latency_ms = sum(h[2] for h in recent[-20:]) / len(recent[-20:])
                snap.success_count_24h = sum(1 for h in recent if h[1])
                snap.fail_count_24h = sum(1 for h in recent if not h[1])

    def get_snapshot(self, slug: str, instance_id: str | None = None) -> AgentCapabilitySnapshot:
        key = f"{slug}:{instance_id}" if instance_id else slug
        with self._lock:
            snap = self._snapshots.get(key)
            if snap is None:
                snap = AgentCapabilitySnapshot(slug=slug, instance_id=instance_id)
            return snap

    def rank_candidates(
        self,
        slugs: list[str],
        *,
        exclude_failed: bool = True,
    ) -> list[tuple[str, float]]:
        """返回 (slug, score) 排序后的候选列表."""
        scored: list[tuple[str, float]] = []
        with self._lock:
            for slug in slugs:
                snap = self._snapshots.get(slug)
                if snap is None:
                    scored.append((slug, 0.5))
                    continue
                if exclude_failed and snap.fail_count_24h >= snap.success_count_24h and snap.success_count_24h > 0:
                    continue
                score = snap.success_rate * 0.6 + max(0, 1.0 - snap.runtime_load) * 0.3 + (1.0 if snap.success_count_24h > 0 else 0.3) * 0.1
                scored.append((slug, score))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored

    def refresh_capabilities(self, slug: str, capabilities: list[str]) -> None:
        with self._lock:
            snap = self._snapshots.setdefault(slug, AgentCapabilitySnapshot(slug=slug))
            snap.capabilities = list(capabilities)

    def dump(self) -> dict[str, Any]:
        with self._lock:
            return {k: {
                "slug": v.slug,
                "instance_id": v.instance_id,
                "success_count_24h": v.success_count_24h,
                "fail_count_24h": v.fail_count_24h,
                "success_rate": round(v.success_rate, 3),
                "avg_latency_ms": round(v.avg_latency_ms, 1),
                "last_seen_ts": v.last_seen_ts,
                "runtime_load": v.runtime_load,
                "capabilities": v.capabilities,
            } for k, v in self._snapshots.items()}


_capability_graph: AgentCapabilityGraph | None = None


def get_capability_graph() -> AgentCapabilityGraph | None:
    global _capability_graph
    if _capability_graph is not None:
        return _capability_graph
    try:
        from agentportcore.engine.config.settings import get_settings
        if not get_settings().enable_runtime_registry:
            return None
        _capability_graph = AgentCapabilityGraph()
        return _capability_graph
    except Exception:
        return None
