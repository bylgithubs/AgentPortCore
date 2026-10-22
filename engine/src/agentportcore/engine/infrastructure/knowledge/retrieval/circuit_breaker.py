from __future__ import annotations

import asyncio
import json
import time
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Optional

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

    from agentportcore.engine.domain.dynamic.services.circuit_breaker_store import CircuitBreakerStateStore


class CircuitState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class RetrieverCircuitBreaker:
    """Knowledge Retriever 层熔断 — 可选择性接入 CircuitBreakerStateStore 实现分布式状态同步。

    - store=None: 纯内存（单实例场景，默认向后兼容）
    - store=<CircuitBreakerStateStore>: 跨节点共享熔断状态（多实例部署场景）
    - progressive_recovery=True: HALF_OPEN 成功后不是直接 CLOSED，而是逐步收紧失败阈值
    """

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        half_open_max_calls: int = 3,
        store: CircuitBreakerStateStore | None = None,
        progressive_recovery: bool = True,
        success_to_close: int = 3,
    ) -> None:
        self.name = name
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._half_open_max_calls = half_open_max_calls
        self._store = store
        self._progressive_recovery = progressive_recovery
        self._success_to_close = success_to_close

        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_failure_time: float = 0.0
        self._half_open_calls = 0
        self._half_open_success = 0
        self._probing = False
        self._lock = asyncio.Lock()

        if self._store:
            self._state = CircuitState(self._store.get_state(self.name))
            self._failure_count = self._store.get_failures(self.name)
            self._half_open_calls = self._store.get_half_open_calls(self.name)
            open_until = self._store.get_open_until(self.name)
            if open_until > 0:
                self._last_failure_time = time.monotonic() - self._recovery_timeout

    @property
    def state(self) -> CircuitState:
        if self._store:
            persistent = self._store.get_state(self.name)
            if persistent != self._state.value:
                self._state = CircuitState(persistent)

        if self._state == CircuitState.OPEN:
            open_until = self._store.get_open_until(self.name) if self._store else 0
            now = time.monotonic()
            timeout_ts = open_until if open_until > 0 else (self._last_failure_time + self._recovery_timeout)
            if now > timeout_ts:
                self._state = CircuitState.HALF_OPEN
                self._half_open_calls = 0
                self._half_open_success = 0
                if self._store:
                    self._store.set_state(self.name, CircuitState.HALF_OPEN.value)
                    self._store.reset_half_open_calls(self.name)
                logger.info(f"circuit {self.name} entering HALF_OPEN {'[distributed]' if self._store else ''}")
        return self._state

    async def call(
        self,
        coro_factory: Callable[[], Coroutine[Any, Any, Any]],
    ) -> Any:
        state = self.state

        if state == CircuitState.OPEN and not self._probing:
            raise CircuitOpenError(self.name)

        if state == CircuitState.HALF_OPEN:
            async with self._lock:
                calls = self._store.get_half_open_calls(self.name) if self._store else self._half_open_calls
                if calls >= self._half_open_max_calls:
                    raise CircuitOpenError(self.name)
                if self._store:
                    self._store.inc_half_open_calls(self.name)
                else:
                    self._half_open_calls += 1

        try:
            result = await coro_factory()
        except Exception:
            await self._on_failure()
            raise

        await self._on_success()
        return result

    async def _on_failure(self) -> None:
        async with self._lock:
            if self._store:
                self._store.inc_failures(self.name)
                self._store.set_open_until(self.name, time.monotonic() + self._recovery_timeout)
            else:
                self._failure_count += 1

            self._last_failure_time = time.monotonic()
            failures = self._store.get_failures(self.name) if self._store else self._failure_count

            if self._state in (CircuitState.CLOSED, CircuitState.HALF_OPEN):
                if failures >= self._failure_threshold:
                    self._state = CircuitState.OPEN
                    if self._store:
                        self._store.set_state(self.name, CircuitState.OPEN.value)
                    logger.warning(
                        f"circuit {self.name} OPEN after {failures} failures {'[distributed]' if self._store else ''}"
                    )
                try:
                    CircuitBreakerAutoProbe.get().schedule(self)
                except Exception as _exc:
                    logger.debug(f"auto-probe schedule skipped: {_exc}")

    async def _on_success(self) -> None:
        async with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._half_open_success += 1
                need = self._success_to_close if self._progressive_recovery else 1
                if self._half_open_success >= need:
                    self._state = CircuitState.CLOSED
                    if self._store:
                        self._store.set_state(self.name, CircuitState.CLOSED.value)
                        self._store.reset(self.name)
                    else:
                        self._failure_count = 0
                        self._half_open_calls = 0
                        self._half_open_success = 0
                    logger.info(
                        f"circuit {self.name} CLOSED (progressive recovery success={self._half_open_success}) "
                        f"{'[distributed]' if self._store else ''}"
                    )
                else:
                    logger.debug(
                        f"circuit {self.name} HALF_OPEN success {self._half_open_success}/{need} — still warming up"
                    )
            elif self._state == CircuitState.CLOSED:
                if self._store:
                    new_count = max(0, self._store.get_failures(self.name) - 1)
                    if new_count == 0:
                        self._store.reset(self.name)
                else:
                    self._failure_count = max(0, self._failure_count - 1)

    def reset(self) -> None:
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_failure_time = 0.0
        self._half_open_calls = 0
        self._half_open_success = 0
        if self._store:
            self._store.set_state(self.name, CircuitState.CLOSED.value)
            self._store.reset(self.name)


class CircuitOpenError(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(f"circuit breaker {name} is OPEN")
        self.name = name


class CircuitBreakerAutoProbe:
    """OPEN 后自动周期探测 —— 无需业务代码手动触发 HALF_OPEN。

    每个 CB 进入 OPEN 时注册到此调度器, 调度器启动一个后台协程:
      每隔 (recovery_timeout / 2) 秒执行一次 probe coroutine,
      成功则把 CB 拉回 CLOSED (已落地的 Redis 分布式版自动同步到所有节点),
      失败则保持 OPEN 并继续排下一次探测。
    """

    _instance: CircuitBreakerAutoProbe | None = None

    def __init__(self) -> None:
        self._probes: dict[str, asyncio.Task[Any]] = {}
        self._registry: dict[str, tuple[RetrieverCircuitBreaker, Callable[[], Awaitable[Any]]]] = {}
        self._stop_event = asyncio.Event()
        self._pubsub_listener_tasks: dict[str, asyncio.Task[Any]] = {}

    @classmethod
    def get(cls) -> CircuitBreakerAutoProbe:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def register(self, cb: RetrieverCircuitBreaker, probe: Callable[[], Awaitable[Any]]) -> None:
        if cb.name not in self._registry:
            self._registry[cb.name] = (cb, probe)
            logger.debug(f"auto-probe: registered {cb.name}")
            if cb._store is not None:
                self._start_pubsub_listener(cb)

    def unregister(self, cb_name: str) -> None:
        self._registry.pop(cb_name, None)
        task = self._probes.pop(cb_name, None)
        if task and not task.done():
            task.cancel()
        pst = self._pubsub_listener_tasks.pop(cb_name, None)
        if pst and not pst.done():
            pst.cancel()

    def _start_pubsub_listener(self, cb: RetrieverCircuitBreaker) -> None:
        if cb.name in self._pubsub_listener_tasks:
            return
        store = cb._store
        if store is None:
            return
        try:
            pubsub = store.subscribe_state_changes(cb.name)
        except Exception:
            return
        if pubsub is None:
            return
        try:
            task = asyncio.get_event_loop().create_task(self._pubsub_loop(cb, pubsub))
        except RuntimeError:
            return
        self._pubsub_listener_tasks[cb.name] = task

    async def _pubsub_loop(self, cb: RetrieverCircuitBreaker, pubsub: Any) -> None:
        try:
            async for msg in pubsub.listen():
                if msg.get("type") != "message":
                    continue
                try:
                    data = json.loads(msg["data"])
                except Exception:
                    continue
                state = data.get("state")
                level = data.get("level")
                if level != cb.name:
                    continue
                if state == "CLOSED":
                    cb._state = CircuitState.CLOSED
                    cb._probing = False
                    self._probes.pop(cb.name, None)
                    logger.debug(f"auto-probe: pub/sub CLOSED → stopped probe for {cb.name}")
                elif state == "OPEN":
                    if cb.name not in self._probes:
                        logger.debug(f"auto-probe: pub/sub OPEN → scheduling probe for {cb.name}")
                        self.schedule(cb)
        except Exception as exc:
            logger.debug(f"auto-probe: pubsub loop exit ({exc})")

    def schedule(self, cb: RetrieverCircuitBreaker) -> None:
        """CB 进入 OPEN 时调用 —— 注册 probe + 启动后台协程。"""
        if cb.name in self._probes and not self._probes[cb.name].done():
            return
        entry = self._registry.get(cb.name)
        if entry is None:
            return
        probe_cb, probe_fn = entry
        task = asyncio.get_event_loop().create_task(self._probe_loop(probe_cb, probe_fn))
        self._probes[cb.name] = task

    async def _probe_loop(self, cb: RetrieverCircuitBreaker, probe_fn: Callable[[], Awaitable[Any]]) -> None:
        interval = max(0.05, cb._recovery_timeout / 2)
        while not self._stop_event.is_set():
            await asyncio.sleep(interval)
            try:
                if cb._store:
                    persistent = cb._store.get_state(cb.name)
                    if persistent != cb._state.value:
                        cb._state = CircuitState(persistent)

                s = cb.state
                if s == CircuitState.CLOSED:
                    self._probes.pop(cb.name, None)
                    logger.debug(f"auto-probe: {cb.name} recovered → CLOSED, stopping")
                    break
                if s == CircuitState.HALF_OPEN:
                    await cb.call(lambda: probe_fn())
                    continue

                cb._probing = True
                try:
                    await cb.call(lambda: probe_fn())
                except CircuitOpenError:
                    pass
                finally:
                    cb._probing = False
            except Exception as exc:
                logger.debug(f"auto-probe: {cb.name} probe err ({exc}); retry")

    def cancel_all(self) -> None:
        for task in self._probes.values():
            if not task.done():
                task.cancel()
        self._probes.clear()


_circuits: dict[str, RetrieverCircuitBreaker] = {}
_store_cache: dict[str, CircuitBreakerStateStore] = {}


def get_circuit_breaker(
    name: str,
    *,
    failure_threshold: int = 5,
    recovery_timeout: float = 30.0,
    half_open_max_calls: int = 3,
    redis_url: str | None = None,
) -> RetrieverCircuitBreaker:
    if name in _circuits:
        existing = _circuits[name]
        if existing._store is None and redis_url:
            from agentportcore.engine.domain.dynamic.services.circuit_breaker_store import CircuitBreakerStateStore

            store = _store_cache.setdefault(redis_url, CircuitBreakerStateStore(redis_url=redis_url, prefix="kb"))
            existing._store = store
            store.set_state(existing.name, existing._state.value)
            if existing._state == CircuitState.OPEN:
                store.set_open_until(existing.name, time.monotonic() + existing._recovery_timeout)
            store.reset_half_open_calls(existing.name)
            logger.info(
                f"circuit {name} upgraded to distributed mode [redis={redis_url}] state={existing._state.value}"
            )
        return existing

    store = None
    if redis_url:
        from agentportcore.engine.domain.dynamic.services.circuit_breaker_store import CircuitBreakerStateStore

        store = _store_cache.setdefault(redis_url, CircuitBreakerStateStore(redis_url=redis_url, prefix="kb"))

    _circuits[name] = RetrieverCircuitBreaker(
        name,
        failure_threshold=failure_threshold,
        recovery_timeout=recovery_timeout,
        half_open_max_calls=half_open_max_calls,
        store=store,
    )
    return _circuits[name]


def reset_all_circuits() -> None:
    for cb in list(_circuits.values()):
        cb.reset()
    _circuits.clear()
    _circuits.clear()