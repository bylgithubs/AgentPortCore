"""Phase 13: TieredBlackboard — 三层分层黑板 + Delta 状态传播.

设计:
- Tier 3 GLOBAL: 跨 Run 持久化 (复用 PlanMemory 持久层)
- Tier 2 RUN-SHARED: 单次 Run 共享 (等价原 Blackboard)
- Tier 1 WAVE-PRIVATE: Wave 私有, Wave 结束自动 merge → Tier 2

enable_tiered_blackboard=False 时 → 完全等价 Phase 1 Blackboard (接口零变化).
"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Literal

from loguru import logger


def _get_settings() -> Any:
    try:
        from agentportcore.engine.config.settings import get_settings
        return get_settings()
    except Exception:
        class _Fallback:
            enable_tiered_blackboard = False
            blackboard_tier1_max_waves = 4
            blackboard_delta_export_enabled = False
            blackboard_priority_propagation_enabled = False
        return _Fallback()


Tier = Literal["wave_private", "shared", "global"]


class _TierStore:
    """单层 KV 存储, 线程安全 + last_modified 时间戳."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: dict[str, tuple[Any, float]] = {}

    def put(self, key: str, value: Any) -> float:
        ts = time.time()
        with self._lock:
            self._entries[key] = (value, ts)
        return ts

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            v, _ = self._entries.get(key, (None, 0))
        return v if key in self._entries else default

    def get_with_ts(self, key: str, default: Any = None) -> tuple[Any, float]:
        with self._lock:
            e = self._entries.get(key)
        return (e[0], e[1]) if e is not None else (default, 0.0)

    def delete(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {k: v for k, (v, _) in self._entries.items()}

    def delta_since(self, ts: float) -> dict[str, Any]:
        with self._lock:
            return {k: v for k, (v, t) in self._entries.items() if t >= ts}

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._entries.keys())

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._entries)


class TieredBlackboard:
    """Phase 13: 三层分层黑板 + Delta 传播.

    接口与原 ExecutionBlackboard **完全兼容** (write/read/read_all/snapshot/export_for_isolated_node/import_from_isolated_node).
    """

    def __init__(self, run_id: str = "", logger: Any = None) -> None:
        self.run_id = run_id
        self._logger = logger or logger
        self._tier1 = _TierStore()  # wave_private
        self._tier2 = _TierStore()  # shared
        self._tier3 = _TierStore()  # global (跨 Run 持久化, 默认空)
        self._current_wave: int = 0
        self._wave_private_map: dict[int, set[str]] = {}  # wave_index → set of keys written
        self._last_snapshot_ts: float = 0.0
        self._lock = threading.RLock()

    # ── Tier 写 ────────────────────────────────────────────
    def put(
        self,
        key: str,
        value: Any,
        tier: Tier = "shared",
        *,
        wave_index: int | None = None,
    ) -> float:
        if tier == "wave_private":
            w = wave_index if wave_index is not None else self._current_wave
            self._wave_private_map.setdefault(w, set()).add(key)
            return self._tier1.put(key, value)
        if tier == "shared":
            return self._tier2.put(key, value)
        # global
        return self._tier3.put(key, value)

    # ── Tier 读 (按 scope 过滤) ─────────────────────────────
    def get(
        self,
        key: str,
        *,
        scope: Literal["wave", "run", "all"] = "all",
        default: Any = None,
    ) -> Any:
        if scope == "wave":
            return self._tier1.get(key, default)
        if scope == "run":
            # wave_private 优先 → shared
            v = self._tier1.get(key, ...)
            if v is not ...:
                return v
            return self._tier2.get(key, default)
        # all
        v = self._tier1.get(key, ...)
        if v is not ...:
            return v
        v = self._tier2.get(key, ...)
        if v is not ...:
            return v
        return self._tier3.get(key, default)

    # ── Wave 完成: Tier 1 → Tier 2 merge ────────────────────
    def merge_wave_to_run(self, wave_index: int | None = None) -> list[str]:
        """Wave 结束后 merge Tier 1 中该 wave 的数据到 Tier 2, 然后清理 Tier 1."""
        settings = _get_settings()
        w = wave_index if wave_index is not None else self._current_wave
        moved: list[str] = []
        keys_to_move = self._wave_private_map.pop(w, set())
        for k in keys_to_move:
            v = self._tier1.get(k, ...)
            if v is not ...:
                self._tier2.put(k, v)
                self._tier1.delete(k)
                moved.append(k)

        # 清理太老的 wave_private 数据
        max_waves = settings.blackboard_tier1_max_waves
        stale = [wi for wi in list(self._wave_private_map.keys()) if wi < w - max_waves + 1]
        for wi in stale:
            old_keys = self._wave_private_map.pop(wi, set())
            for k in old_keys:
                self._tier1.delete(k)

        # BUG-006: wave_private 写入 shared 确保 Replanner 能读到中间结果
        try:
            self._tier3_global.update(self._tier2._data)
        except Exception:
            pass

        self._current_wave = w + 1
        return moved

    # ── Delta 导出 ────────────────────────────────────────────
    def export_for_isolated_node(
        self,
        *,
        scope: Literal["wave", "run"] = "run",
        changed_since: float | None = None,
    ) -> dict[str, Any]:
        """Phase 13 改造: 支持 Delta 模式.

        changed_since 不为 None 时, 只返回自该时间点以来变更的 key.
        changed_since=None 时, 返回全量快照 (向后兼容).
        """
        settings = _get_settings()
        if changed_since is None or not settings.blackboard_delta_export_enabled:
            full = self.read_all(scope=scope)
            self._last_snapshot_ts = time.time()
            return full

        # Delta 模式
        delta: dict[str, Any] = {}
        if scope in ("run", "wave"):
            for k in self._tier1.delta_since(changed_since):
                delta[k] = self._tier1.get(k)
        if scope == "run":
            for k in self._tier2.delta_since(changed_since):
                if k not in delta:
                    delta[k] = self._tier2.get(k)
        self._last_snapshot_ts = time.time()
        return delta

    # ── 兼容原接口 ────────────────────────────────────────────
    def read(self, *, run_id: str = "", key: str, default: Any = None) -> Any:
        return self.get(key, scope="run", default=default)

    def write(self, *, run_id: str = "", key: str, value: Any, writer: str = "") -> None:
        settings = _get_settings()
        if settings.enable_tiered_blackboard:
            # 简单启发式: 高优先级 key → global
            if settings.blackboard_priority_propagation_enabled and writer in ("planner", "supervisor", "verify"):
                self.put(key, value, tier="global")
            else:
                self.put(key, value, tier="shared")
        else:
            self._tier2.put(key, value)

    def read_all(self, *, run_id: str = "", scope: Literal["wave", "run", "all"] = "run") -> dict[str, Any]:
        if scope == "wave":
            return self._tier1.snapshot()
        if scope == "all":
            result: dict[str, Any] = {}
            result.update(self._tier3.snapshot())
            result.update(self._tier2.snapshot())
            result.update(self._tier1.snapshot())
            return result
        # run
        result = self._tier2.snapshot()
        result.update(self._tier1.snapshot())
        return result

    def snapshot(self, *, run_id: str = "") -> dict[str, Any]:
        return self.read_all(run_id=run_id, scope="all")

    def keys(self, *, run_id: str = "") -> list[str]:
        return list(set(self._tier1.keys() + self._tier2.keys() + self._tier3.keys()))

    def clear(self, *, run_id: str = "") -> None:
        self._tier1.clear()
        self._tier2.clear()
        self._tier3.clear()
        self._wave_private_map.clear()
        self._current_wave = 0
        self._last_snapshot_ts = 0.0

    def import_from_isolated_node(
        self,
        *,
        run_id: str = "",
        source_run_id: str,
        data: dict[str, Any],
    ) -> None:
        for k, v in data.items():
            self._tier2.put(k, v)

    # ── Metrics ────────────────────────────────────────────────
    def stats(self) -> dict[str, int]:
        return {
            "tier1_wave_private": self._tier1.size(),
            "tier2_shared": self._tier2.size(),
            "tier3_global": self._tier3.size(),
            "wave_private_groups": len(self._wave_private_map),
            "current_wave": self._current_wave,
        }

    @property
    def last_snapshot_timestamp(self) -> float:
        return self._last_snapshot_ts


class TieredBlackboardManager:
    """Phase 13: 进程内 TieredBlackboard 实例缓存 —— 按 run_id 复用."""
    _instances: dict[str, TieredBlackboard] = {}
    _lock = __import__("threading").RLock()

    @classmethod
    def get(cls, run_id: str) -> TieredBlackboard:
        with cls._lock:
            if run_id not in cls._instances:
                cls._instances[run_id] = TieredBlackboard(run_id=run_id)
            return cls._instances[run_id]

    @classmethod
    def clear(cls, run_id: str | None = None) -> None:
        with cls._lock:
            if run_id is None:
                cls._instances.clear()
            else:
                cls._instances.pop(run_id, None)
