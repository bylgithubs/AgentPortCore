from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.null_logger import NullLogger
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.logger import LoggerPort


@dataclass
class BlackboardEntry:
    key: str
    value: Any
    written_by: str
    written_at: float
    version: int = 1


@dataclass
class _RunStore:
    entries: dict[str, BlackboardEntry] = field(default_factory=dict)
    last_accessed: float = field(default_factory=time.time)


class ExecutionBlackboard:
    """DAG / 多Agent 执行期间的共享状态层（Blackboard 经典多Agent模式）

    设计要点：
    1. 内存存储 + 可选持久化到 Run.execution_history JSONB
    2. 支持事件订阅（Agent A 写入后 Agent B 可触发）
    3. 每个 Run 独立 Blackboard（通过 run_id 隔离）
    4. 带版本号的乐观并发控制（OCC）：asyncio 单线程下 dict 操作天然串行，
       版本号检查已足够防覆盖；多进程场景应改用数据库 CAS
    5. Subscriber 回调异步派发（asyncio.create_task），避免阻塞 write
    6. 自动清理长时间未访问的 Run store（防止内存泄漏）
    """

    MAX_IDLE_SECONDS = 1800
    MAX_SNAPSHOT_BYTES = 1_048_576

    def __init__(self, logger: LoggerPort | None = None) -> None:
        self._logger: LoggerPort = logger or NullLogger()
        self._store: dict[str, _RunStore] = {}
        self._subscribers: dict[str, list] = {}
        self._cleanup_task: asyncio.Task | None = None

    def set_logger(self, logger: LoggerPort) -> None:
        self._logger = logger

    # ── 生命周期 ────────────────────────────────────────────

    def start_cleanup_loop(self) -> None:
        if self._cleanup_task is None:
            self._cleanup_task = safe_create_task(self._idle_cleanup_loop())

    def stop_cleanup_loop(self) -> None:
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            self._cleanup_task = None

    async def _idle_cleanup_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(300)
                self._cleanup_idle_runs()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._logger.error(f"blackboard cleanup loop error: {exc}", exc_info=True)

    def _cleanup_idle_runs(self) -> None:
        now = time.time()
        expired = [rid for rid, rs in self._store.items() if now - rs.last_accessed > self.MAX_IDLE_SECONDS]
        for rid in expired:
            self.clear(run_id=rid)
            self._logger.debug(f"blackboard: auto-cleaned idle run store={rid}")

    # ── 内部 ────────────────────────────────────────────────

    def _ensure_run_store(self, run_id: str) -> _RunStore:
        rs = self._store.get(run_id)
        if rs is None:
            rs = _RunStore()
            self._store[run_id] = rs
        else:
            rs.last_accessed = time.time()
        return rs

    def _fire_and_forget(self, coro, *, name: str | None = None) -> asyncio.Task | None:
        """Schedule a coroutine as a fire-and-forget task with exception handling.

        In async contexts (running event loop) the coroutine becomes a Task
        with a done_callback that logs exceptions.  In sync contexts (tests,
        CLI) ``asyncio.get_running_loop()`` raises, so we fall back to
        ``asyncio.run()`` to avoid orphan coroutines triggering pytest's
        "coroutine was never awaited" RuntimeWarning.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            try:
                asyncio.run(coro)
            except Exception as exc:
                self._logger.debug(f"fire-and-forget sync fallback error: {exc}")
            return None

        task = loop.create_task(coro, name=name)

        def _on_done(t: asyncio.Task) -> None:
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                self._logger.error(f"blackboard subscriber task failed: name={t.get_name()} error={exc}")

        task.add_done_callback(_on_done)
        return task

    def _dispatch_subscribers(self, run_id: str, key: str, value: Any, writer: str, version: int) -> None:
        keyed = list(self._subscribers.get(f"{run_id}:{key}", []))
        wildcard = list(self._subscribers.get(f"{run_id}:*", []))
        for cb in keyed + wildcard:
            try:
                coro = cb(key, value, writer, version)
                if asyncio.iscoroutine(coro):
                    self._fire_and_forget(coro, name=f"bb:{run_id}:{key}")
                elif inspect.iscoroutinefunction(cb):
                    self._fire_and_forget(cb(key, value, writer, version), name=f"bb:{run_id}:{key}")
                else:
                    self._fire_and_forget(
                        self._run_sync_callback(cb, key, value, writer, version),
                        name=f"bb:{run_id}:{key}",
                    )
            except Exception as exc:
                self._logger.debug(f"blackboard subscriber dispatch error: {exc}")

    async def _run_sync_callback(self, cb, *args) -> None:
        try:
            cb(*args)
        except Exception as exc:
            self._logger.debug(f"blackboard sync callback error: {exc}")

    # ── 公开 API ─────────────────────────────────────────────

    def write(
        self,
        *,
        run_id: str,
        key: str,
        value: Any,
        writer: str,
        expected_version: int | None = None,
    ) -> bool:
        store = self._ensure_run_store(run_id).entries
        existing = store.get(key)

        if expected_version is not None:
            if existing is None:
                return False
            if existing.version != expected_version:
                self._logger.debug(
                    f"blackboard OCC conflict run={run_id} key={key} "
                    f"expected={expected_version} actual={existing.version}"
                )
                return False

        version = (existing.version + 1) if existing else 1
        store[key] = BlackboardEntry(
            key=key,
            value=value,
            written_by=writer,
            written_at=time.time(),
            version=version,
        )
        self._dispatch_subscribers(run_id, key, value, writer, version)
        return True

    def read(self, *, run_id: str, key: str, default: Any = None) -> Any:
        store = self._ensure_run_store(run_id).entries
        entry = store.get(key)
        return entry.value if entry else default

    def get_entry(self, *, run_id: str, key: str) -> BlackboardEntry | None:
        return self._ensure_run_store(run_id).entries.get(key)

    def read_all(self, *, run_id: str) -> dict[str, Any]:
        store = self._ensure_run_store(run_id).entries
        return {k: e.value for k, e in store.items()}

    def subscribe(self, *, run_id: str, key: str, callback) -> None:
        self._subscribers.setdefault(f"{run_id}:{key}", []).append(callback)

    def subscribe_all(self, *, run_id: str, callback) -> None:
        self._subscribers.setdefault(f"{run_id}:*", []).append(callback)

    def clear(self, *, run_id: str) -> None:
        self._store.pop(run_id, None)
        self._subscribers.pop(f"{run_id}:*", None)
        prefix = f"{run_id}:"
        keys_to_remove = [k for k in self._subscribers if k.startswith(prefix)]
        for k in keys_to_remove:
            del self._subscribers[k]

    def keys(self, *, run_id: str) -> list[str]:
        return list(self._ensure_run_store(run_id).entries.keys())

    def snapshot(self, *, run_id: str) -> dict[str, dict]:
        store = self._ensure_run_store(run_id).entries
        return {k: {"value": e.value, "written_by": e.written_by, "version": e.version} for k, e in store.items()}

    def export_for_isolated_node(
        self,
        *,
        run_id: str | None = None,
        selected_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        """导出当前 Blackboard 的可序列化快照 — 供 ISOLATED 模式子 Agent 初始上下文使用.

        - 若 run_id 为 None, 返回空 dict (无父上下文)
        - 若 selected_keys 指定, 仅导出这些 key (数据切片)
        - 值要求 JSON 可序列化, 不可序列化的转为 str
        - 总 payload 大小超过 settings.blackboard_max_snapshot_bytes (默认 1MB) 时抛 ValueError
        """
        if run_id is None:
            return {}
        snap = self.snapshot(run_id=run_id)
        result: dict[str, Any] = {}
        for k, v in snap.items():
            if selected_keys is not None and k not in selected_keys:
                continue
            val = v.get("value")
            try:
                import json

                json.dumps(val, default=str)
            except (TypeError, ValueError):
                val = str(val)
            result[k] = val
        try:
            import json

            payload_size = len(json.dumps(result, default=str).encode("utf-8"))
            limit = self._resolve_snapshot_limit()
            if payload_size > limit:
                raise ValueError(
                    f"blackboard snapshot too large: {payload_size} bytes "
                    f"(limit {limit}). Use selected_keys to narrow scope."
                )
        except ImportError:
            pass
        return result

    def _resolve_snapshot_limit(self) -> int:
        try:
            from agentportcore.engine.config.settings import get_settings

            return get_settings().blackboard_max_snapshot_bytes
        except Exception:
            return self.MAX_SNAPSHOT_BYTES

    def import_from_isolated_node(
        self,
        *,
        run_id: str,
        source_run_id: str | None = None,
        key_prefix: str = "isolated_",
    ) -> None:
        """将 ISOLATED 模式子 Agent 的 Blackboard 回写到父 Agent 的 Blackboard.

        - source_run_id 为子 Run 的 run_id
        - 回写时加 key_prefix 避免命名冲突
        - 回写者标记为 "isolated_import"
        """
        if source_run_id is None:
            return
        source_snap = self.snapshot(run_id=source_run_id)
        for k, v in source_snap.items():
            self.write(
                run_id=run_id,
                key=f"{key_prefix}{k}",
                value=v.get("value"),
                writer="isolated_import",
            )


execution_blackboard = ExecutionBlackboard()
